#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ccx_world.py - Cube Creator X ワールドセーブ (adv_wld_*.sav) の解析・編集ツール  【改良版】

■ 形式（実セーブで検証済み）
  ファイル = 「FrELaIcP」記録の並び
    記録 = magic[8] + 圧縮サイズ u64 + 展開サイズ u64 + LZ4ブロック(見出しなし)
  記録を展開して連結したものが WLDB ストリーム
    WLDB ヘッダ 24B : "WLDB" + u32 + u16(ver=1) + 14B 0
    ペイロード先頭 278B : ワールド設定（+48 のu32 = チャンク数 3136 など）
    チャンク列 : 各チャンク = ヘッダブロック + セル 49152 x 2B (98,304B)  (x 3136 個)
      ヘッダブロック = u32(L) ... u32(cx) u32(cz)、全長 L+12。普通は L=12 で24B（0,0,0 を挟む）
      L が大きいチャンクは間に追加データを持つ（実セーブで 1796 や 5364 を確認。中身は未解析で原本のまま保持）
      チャンク0だけヘッダ無しで 302 から始まる。チャンク k のセルはその直前のヘッダの直後
      世界 = 56 x 56 チャンク、各 16 x 16 x 192   (X=896, Y=192, Z=896)
      セル = u16 リトルエンディアン。下位11ビット = cube_id (0..2047)、上位5ビット = 状態（向き・光など）
      並び : chunk = cz*56 + cx 、cell = y*256 + z*16 + x
    末尾 : 最後のチャンクの後ろのデータ（約2.9KB。そのまま保持）

■ 改良点
  ・【重要な修正】チャンクの間に24Bのヘッダがあるのに、元コードは無視して詰めて読んでいた
    → 地形が斜めにずれ、座標も合わず、編集するとヘッダを壊す原因だった。ヘッダ込みで正しく読む
  ・チャンクヘッダの長さが可変なセーブ（追加データ付き）にも対応。読み込み・編集・保存ができ、追加データはそのまま残る
  ・【重要な修正2】cube_id は1バイトではなく下位11ビット（256以上のブロック=家具など が下位バイトの別ブロックに化けていた）
  ・読み込みのメモリ使用量を約 1.5GB → 約 0.4GB に削減（中間コピーを廃止）
  ・壊れた/途中で切れたファイルでも、原因が分かるメッセージを出す（トレースバックを出さない）
  ・名前表(tables/*.tsv)の列が違っても、落ちずに「名前なし」で続行
  ・保存: 変更が無い記録は元の圧縮データをそのまま再利用（編集していない部分は元ファイルとバイト一致）
          一時ファイルに書いてから置換、保存後に自動で再読み込み検証、元ファイルは上書きしない
  ・fill を numpy で高速化、replace（cube_id 一括置換）と check（診断）を追加
  ・LZ4 圧縮が必要なのは「編集した記録がある時だけ」(pip install lz4)。閲覧/情報表示は不要

■ 使い方
  python3 ccx_world.py check   A.sav                      # 診断（まずこれ）
  python3 ccx_world.py info    A.sav
  python3 ccx_world.py get     A.sav 552 19 690
  python3 ccx_world.py set     A.sav 552 19 690 3 [state] -o edited.sav   # cube_id 0..2047, state 0..31
  python3 ccx_world.py fill    A.sav 100 60 100 120 70 120 1 [state] -o filled.sav
  python3 ccx_world.py replace A.sav 1 2 -o out.sav        # 全域の cube_id 1 を 2 に
  python3 ccx_world.py names   A.sav
  python3 ccx_world.py map     A.sav -o top.png
  python3 ccx_world.py slice   A.sav 100 -o y100.png

  座標 (x,y,z): 0<=x<896, 0<=y<192, 0<=z<896。-o 省略時は <元名>.edited.sav
"""
import os
import struct
import sys
import zlib

try:
    import numpy as np
except ImportError:
    print("numpy が必要です:  pip install numpy")
    raise

try:
    import lz4.block as _lz4block
except ImportError:
    _lz4block = None

MAGIC = b"FrELaIcP"
RECORD_HEAD = 24
WLDB_HEAD = 24
PAYLOAD_HEAD = 278
CUBE_START = WLDB_HEAD + PAYLOAD_HEAD  # 302
CHUNK_COUNT_OFFSET = WLDB_HEAD + 48    # ペイロード内のチャンク数 u32

GRID = 56
CHUNK_W, CHUNK_D, CHUNK_H = 16, 16, 192
CHUNK_CELLS = CHUNK_W * CHUNK_D * CHUNK_H  # 49152
WORLD_X = GRID * CHUNK_W   # 896
WORLD_Y = CHUNK_H          # 192
WORLD_Z = GRID * CHUNK_D   # 896
NCHUNKS = GRID * GRID      # 3136
CHUNK_DATA = CHUNK_CELLS * 2            # 98,304
CHUNK_HEAD = 24
CHUNK_STRIDE = CHUNK_HEAD + CHUNK_DATA  # 98,328
CUBE_BYTES = NCHUNKS * CHUNK_DATA       # 308,281,344（セル部分の合計）
CUBE_END = CUBE_START + (NCHUNKS - 1) * CHUNK_STRIDE + CHUNK_DATA  # 最後のセルの終わり

CLOUD_ID = 80
N_IDS = 2048               # cube_id は下位11ビット (0..2047)。上位5ビットが状態
MAX_HEAD_BLOCK = 1 << 20   # チャンクヘッダブロックの上限(1MB)。これ以上は破損とみなす
MAX_RECORD = 1 << 28       # 1記録の展開サイズ上限(256MB)。これ以上は破損とみなす
DEFAULT_RECORD = 16 * 1024 * 1024


# ----------------------------------------------------------------------------
# LZ4（ブロック形式、見出しなし）
# ----------------------------------------------------------------------------
def _lz4_decompress_py(src, expected=None):
    """純Python版（lz4 モジュールが無い時の代替）"""
    out = bytearray()
    i, n = 0, len(src)
    while i < n:
        tok = src[i]; i += 1
        ll = tok >> 4
        if ll == 15:
            while True:
                b = src[i]; i += 1
                ll += b
                if b != 255:
                    break
        out += src[i:i + ll]; i += ll
        if i >= n:
            break
        off = src[i] | (src[i + 1] << 8); i += 2
        if off == 0 or off > len(out):
            raise ValueError(f"LZ4 の offset が不正です ({off})")
        ml = tok & 15
        if ml == 15:
            while True:
                b = src[i]; i += 1
                ml += b
                if b != 255:
                    break
        ml += 4
        start = len(out) - off
        if off >= ml:
            out += out[start:start + ml]
        else:
            pat = bytes(out[start:])
            out += (pat * (ml // off + 1))[:ml]
    if expected is not None and len(out) != expected:
        raise ValueError(f"LZ4 展開サイズが合いません: {len(out)} (期待 {expected})")
    return bytes(out)


def lz4_decompress(src, expected=None):
    if _lz4block is not None and expected is not None:
        try:
            return _lz4block.decompress(bytes(src), uncompressed_size=expected)
        except Exception as e:  # lz4.block.LZ4BlockError など
            raise ValueError(f"LZ4 展開に失敗: {e}")
    try:
        return _lz4_decompress_py(src, expected)
    except IndexError:
        raise ValueError("LZ4 データが途中で切れています")


def lz4_compress(src):
    if _lz4block is None:
        raise RuntimeError("編集した記録の圧縮に lz4 モジュールが必要です:  pip install lz4")
    return _lz4block.compress(bytes(src), store_size=False)


# ----------------------------------------------------------------------------
# World
# ----------------------------------------------------------------------------
class World:
    """
    self.cube : [チャンク, y, z, x, 2] の uint8 ビュー（コピーではなく buf の一部）
                cube[...,0] = cube_id, cube[...,1] = 状態
    """

    def __init__(self, wldb, records_meta=None, orig_comp=None, orig_crc=None, src_path=None):
        if isinstance(wldb, np.ndarray):
            buf = wldb
        else:
            buf = np.frombuffer(bytearray(wldb), dtype=np.uint8)
        if len(buf) < CUBE_START or bytes(buf[0:4]) != b"WLDB":
            raise ValueError("WLDB ヘッダがありません（このファイルは adv_wld 形式ではない可能性）")
        self._buf = buf
        self.total = struct.unpack_from("<I", buf, 4)[0]
        self.version = struct.unpack_from("<H", buf, 8)[0]
        nchunks = struct.unpack_from("<I", buf, CHUNK_COUNT_OFFSET)[0]
        grid = int(round(nchunks ** 0.5))
        if nchunks != NCHUNKS or grid != GRID:
            raise ValueError(
                f"想定外のワールド寸法です: チャンク数={nchunks} (想定 {NCHUNKS} = {GRID}x{GRID})。"
                "ワールドサイズが違うセーブは未対応です")
        if len(buf) < CUBE_END:
            raise ValueError(
                f"データが短すぎます: {len(buf):,d}B（必要 {CUBE_END:,d}B 以上）。"
                "ファイルが途中で切れているか、形式が違います")
        self.head = bytes(buf[:CUBE_START])
        self.records_meta = records_meta or []
        self._orig_comp = orig_comp
        self._orig_crc = orig_crc
        self.src_path = os.path.abspath(src_path) if src_path else None
        self.variable = False   # True: 一部のチャンクのヘッダが長い（追加データ付き）
        self.extras = []        # [(チャンク番号, 追加データのバイト数, 先頭バイト)]
        self._starts = None
        self._layout()

    # ---- チャンク配置の解析 ----
    def _layout(self):
        """各チャンクの前のヘッダブロックは [L u32][...][cx u32][cz u32]、全長 L+12（通常 L=12 で24B）。
        L が大きいチャンクは間に追加データを持つ。ブロックは読み飛ばして原本のまま保持する。"""
        buf = self._buf
        n = len(buf)
        starts = [CUBE_START]
        pos = CUBE_START + CHUNK_DATA
        for j in range(1, NCHUNKS):
            cz, cx = divmod(j, GRID)
            if pos + CHUNK_HEAD > n:
                raise ValueError(f"チャンク {j} のヘッダがファイル末尾を越えています（データが途中で切れています）")
            L = struct.unpack_from("<I", buf, pos)[0]
            blk = L + 12
            if L < 12 or blk > MAX_HEAD_BLOCK or pos + blk > n or \
                    struct.unpack_from("<2I", buf, pos + blk - 8) != (cx, cz):
                h = struct.unpack_from("<6I", buf, pos)
                raise ValueError(
                    f"チャンク {j}（cx={cx}, cz={cz}）の手前のヘッダが解釈できません（位置 {pos:,d}、先頭の値 {h}）。"
                    f"チャンク {j - 1} 付近が壊れているか、未知の形式です")
            if blk != CHUNK_HEAD:
                self.extras.append((j, blk - CHUNK_HEAD, bytes(buf[pos + 4:pos + 4 + min(blk - 12, 28)])))
            starts.append(pos + blk)
            pos = pos + blk + CHUNK_DATA
        if pos > n:
            raise ValueError("最後のチャンクのデータがファイル末尾を越えています（データが途中で切れています）")
        self.trailer = bytes(buf[pos:])
        if not self.extras:
            # 全チャンク等間隔: コピーなしのストライド付きビュー（書き込み可）
            self.cube = np.ndarray(
                (NCHUNKS, CHUNK_H, CHUNK_D, CHUNK_W, 2), dtype=np.uint8, buffer=buf, offset=CUBE_START,
                strides=(CHUNK_STRIDE, CHUNK_D * CHUNK_W * 2, CHUNK_W * 2, 2, 1))
        else:
            # 間隔が不揃い: セルだけ連続配列にコピー。保存時に原位置へ書き戻す
            self.variable = True
            self._starts = starts
            cube = np.empty((NCHUNKS, CHUNK_H, CHUNK_D, CHUNK_W, 2), dtype=np.uint8)
            for j, st in enumerate(starts):
                cube[j] = buf[st:st + CHUNK_DATA].reshape(CHUNK_H, CHUNK_D, CHUNK_W, 2)
            self.cube = cube
        self._cube6 = self.cube.reshape(GRID, GRID, CHUNK_H, CHUNK_D, CHUNK_W, 2)

    def _sync(self):
        """間隔が不揃いのセーブ: 編集内容を原本バッファの元の位置へ書き戻す"""
        if self.variable:
            for j, st in enumerate(self._starts):
                self._buf[st:st + CHUNK_DATA] = self.cube[j].reshape(-1)

    @property
    def wldb(self):
        return self.to_wldb()

    # ---- 読み込み ----
    @classmethod
    def load(cls, path):
        if not os.path.exists(path):
            raise ValueError(f"ファイルが見つかりません: {path}")
        size = os.path.getsize(path)
        if size == 0:
            raise ValueError("ファイルのサイズが 0 です")
        metas = []
        with open(path, "rb") as f:
            pos, n = 0, 0
            # 1周目: 見出しだけ走査して構造と総サイズを確認
            while pos < size:
                f.seek(pos)
                head = f.read(RECORD_HEAD)
                if len(head) < RECORD_HEAD:
                    raise ValueError(
                        f"記録 {n} の見出しが途中で切れています（位置 {pos:,d}、残り {len(head)}B）。"
                        "コピー/ダウンロードが不完全な可能性があります")
                if head[:8] != MAGIC:
                    raise ValueError(
                        f"記録 {n}（位置 {pos:,d}）の先頭が FrELaIcP ではありません: {head[:8].hex()}。"
                        "別形式のファイルか、破損しています")
                csize, usize = struct.unpack_from("<QQ", head, 8)
                if usize == 0 or usize > MAX_RECORD:
                    raise ValueError(f"記録 {n} の展開サイズが異常です: {usize:,d}B（破損の可能性）")
                if csize > size - pos - RECORD_HEAD:
                    raise ValueError(
                        f"記録 {n} が途中で切れています: 圧縮 {csize:,d}B が必要、残り {size - pos - RECORD_HEAD:,d}B。"
                        "ファイルが不完全です（コピー中断・容量不足など）")
                metas.append((pos, csize, usize))
                pos += RECORD_HEAD + csize
                n += 1
            if not metas:
                raise ValueError("記録が1つもありません")
            total = sum(m[2] for m in metas)
            try:
                buf = np.empty(total, dtype=np.uint8)
            except MemoryError:
                raise ValueError(f"メモリ不足です（約 {total // (1 << 20)}MB 必要）。他のアプリを閉じてください")
            # 2周目: 展開して1本のバッファへ直接書き込む（中間コピーなし）
            off = 0
            comps, crcs = [], []
            for i, (p, cs, us) in enumerate(metas):
                f.seek(p + RECORD_HEAD)
                comp = f.read(cs)
                try:
                    raw = lz4_decompress(comp, us)
                except ValueError as e:
                    raise ValueError(f"記録 {i}（位置 {p:,d}）: {e}")
                buf[off:off + us] = np.frombuffer(raw, dtype=np.uint8)
                crcs.append(zlib.crc32(raw))
                comps.append(comp)
                off += us
                del raw
        w = cls(buf, [(m[1], m[2]) for m in metas], comps, crcs, src_path=path)
        return w

    # ---- 座標変換 ----
    @staticmethod
    def world_to_cell(x, y, z):
        if not (0 <= x < WORLD_X and 0 <= y < WORLD_Y and 0 <= z < WORLD_Z):
            raise IndexError(f"座標範囲外: ({x},{y},{z})  範囲 x:0..{WORLD_X-1} y:0..{WORLD_Y-1} z:0..{WORLD_Z-1}")
        cx, lx = divmod(x, CHUNK_W)
        cz, lz = divmod(z, CHUNK_D)
        return cz * GRID + cx, y, lz, lx

    @staticmethod
    def _ids_of(c):
        """末尾が2バイト(lo,hi)の配列 → cube_id(11bit) の uint16 配列"""
        return c[..., 0].astype(np.uint16) | ((c[..., 1] & 7).astype(np.uint16) << 8)

    @staticmethod
    def _check_cs(cube_id, state):
        if not (0 <= cube_id < N_IDS):
            raise ValueError(f"cube_id は 0..{N_IDS - 1}")
        if not (0 <= state <= 31):
            raise ValueError("state は 0..31（上位5ビット）")

    def get_block(self, x, y, z):
        """(cube_id[11bit], state[5bit]) を返す"""
        chunk, yy, lz, lx = self.world_to_cell(x, y, z)
        c = self.cube[chunk, yy, lz, lx]
        lo, hi = int(c[0]), int(c[1])
        return lo | ((hi & 7) << 8), hi >> 3

    def set_block(self, x, y, z, cube_id, state=0):
        self._check_cs(cube_id, state)
        chunk, yy, lz, lx = self.world_to_cell(x, y, z)
        self.cube[chunk, yy, lz, lx, 0] = cube_id & 255
        self.cube[chunk, yy, lz, lx, 1] = (cube_id >> 8) | (state << 3)

    def fill(self, x0, y0, z0, x1, y1, z1, cube_id, state=0):
        self._check_cs(cube_id, state)
        xa, xb = sorted((x0, x1)); ya, yb = sorted((y0, y1)); za, zb = sorted((z0, z1))
        self.world_to_cell(xa, ya, za)
        self.world_to_cell(xb, yb, zb)  # 範囲チェック
        xs = np.arange(xa, xb + 1); ys = np.arange(ya, yb + 1); zs = np.arange(za, zb + 1)
        idx = (zs[:, None, None] // CHUNK_D, xs[None, :, None] // CHUNK_W, ys[None, None, :],
               zs[:, None, None] % CHUNK_D, xs[None, :, None] % CHUNK_W)
        self._cube6[idx + (0,)] = cube_id & 255
        self._cube6[idx + (1,)] = (cube_id >> 8) | (state << 3)
        return len(xs) * len(ys) * len(zs)

    def replace_id(self, old, new, state=None):
        """全域の cube_id=old を new に置換（状態は維持。state 指定時はそれに）。置換した数を返す"""
        self._check_cs(new, 0 if state is None else state)
        n = 0
        for i in range(0, NCHUNKS, 64):
            part = self.cube[i:i + 64]
            m = self._ids_of(part) == old
            c = int(m.sum())
            if c:
                lo = part[..., 0]
                hi = part[..., 1]
                lo[m] = new & 255
                if state is None:
                    hi[m] = (hi[m] & np.uint8(0xF8)) | np.uint8(new >> 8)
                else:
                    hi[m] = np.uint8((new >> 8) | (state << 3))
                n += c
        return n

    # ---- 取り出し（コピー最小）----
    def layer(self, y):
        """高さ y の水平断面 cube_id を [z, x] (uint16) で返す（約1.6MB）"""
        lo = self._cube6[:, :, y, :, :, 0]            # [cz][cx][z][x]
        hi = self._cube6[:, :, y, :, :, 1]
        a = lo.astype(np.uint16) | ((hi & 7).astype(np.uint16) << 8)
        return a.transpose(0, 2, 1, 3).reshape(WORLD_Z, WORLD_X)

    def chunk_ids(self, k):
        """チャンク k の cube_id を [y, z, x] (uint16) で返す"""
        return self._ids_of(self.cube[k])

    def region(self, x0, x1, z0, z1):
        """範囲 [x0,x1) x [z0,z1) の cube_id を [y, z, x] (uint16) で返す"""
        x0, z0 = max(0, x0), max(0, z0)
        x1, z1 = min(WORLD_X, x1), min(WORLD_Z, z1)
        out = np.zeros((CHUNK_H, z1 - z0, x1 - x0), dtype=np.uint16)
        for cz in range(z0 // CHUNK_D, (z1 - 1) // CHUNK_D + 1):
            for cx in range(x0 // CHUNK_W, (x1 - 1) // CHUNK_W + 1):
                ids = self._ids_of(self._cube6[cz, cx])        # [y, z, x]
                gx, gz = cx * CHUNK_W, cz * CHUNK_D
                xa, xb = max(x0, gx), min(x1, gx + CHUNK_W)
                za, zb = max(z0, gz), min(z1, gz + CHUNK_D)
                out[:, za - z0:zb - z0, xa - x0:xb - x0] = ids[:, za - gz:zb - gz, xa - gx:xb - gx]
        return out

    def as_world(self):
        """cube_id を [y, z, x] (uint16) で返す（約308MBのコピー。必要な時だけ使う）"""
        return self.region(0, WORLD_X, 0, WORLD_Z)

    def heightmap(self, exclude_cloud=True):
        """各 (z,x) の地表の高さと cube_id。上の層から順に走査（追加メモリほぼ不要）。
        返り値 (height[z,x] 無しは-1, id[z,x] 無しは-1)"""
        height = np.full((WORLD_Z, WORLD_X), -1, dtype=np.int16)
        ids = np.full((WORLD_Z, WORLD_X), -1, dtype=np.int16)
        done = np.zeros((WORLD_Z, WORLD_X), dtype=bool)
        for y in range(CHUNK_H - 1, -1, -1):
            l = self.layer(y)
            solid = (l != 0) & ~done
            if exclude_cloud:
                solid &= (l != CLOUD_ID)
            height[solid] = y
            ids[solid] = l[solid]
            done |= solid
        return height, ids

    def count_ids(self):
        """cube_id ごとのセル数 (長さ 2048)"""
        counts = np.zeros(N_IDS, dtype=np.int64)
        for i in range(0, NCHUNKS, 64):
            counts += np.bincount(self._ids_of(self.cube[i:i + 64]).ravel(), minlength=N_IDS)
        return counts

    # ---- 書き戻し ----
    def to_wldb(self):
        self._sync()
        return bytes(self._buf)

    def save(self, path, verify=True):
        """保存。返り値 (ファイルサイズ, 再圧縮した記録数, 再利用した記録数)"""
        self._sync()
        if self.src_path and os.path.abspath(path) == self.src_path:
            raise ValueError("元ファイルへの上書きは行いません。別名で保存してください (-o)")
        sizes = [u for (_, u) in self.records_meta] or None
        if sizes is None:
            n = len(self._buf)
            sizes = [min(DEFAULT_RECORD, n - p) for p in range(0, n, DEFAULT_RECORD)]
        can_reuse = (self._orig_comp is not None and self._orig_crc is not None
                     and len(sizes) == len(self._orig_comp))
        mv = memoryview(self._buf)
        tmp = path + ".tmp"
        recompressed = reused = 0
        crcs = []
        try:
            with open(tmp, "wb") as f:
                off = 0
                for i, us in enumerate(sizes):
                    piece = mv[off:off + us]
                    crc = zlib.crc32(piece)
                    crcs.append(crc)
                    if can_reuse and crc == self._orig_crc[i]:
                        comp = self._orig_comp[i]
                        reused += 1
                    else:
                        comp = lz4_compress(piece)
                        recompressed += 1
                    f.write(MAGIC + struct.pack("<QQ", len(comp), us))
                    f.write(comp)
                    off += us
            if verify:
                self._verify(tmp, sizes, crcs)
            os.replace(tmp, path)
        except BaseException:
            if os.path.exists(tmp):
                os.remove(tmp)
            raise
        finally:
            del mv
        return os.path.getsize(path), recompressed, reused

    @staticmethod
    def _verify(path, sizes, crcs):
        with open(path, "rb") as f:
            for i, us in enumerate(sizes):
                head = f.read(RECORD_HEAD)
                if head[:8] != MAGIC:
                    raise RuntimeError(f"保存検証に失敗: 記録 {i} の見出しが不正")
                cs, u2 = struct.unpack_from("<QQ", head, 8)
                if u2 != us:
                    raise RuntimeError(f"保存検証に失敗: 記録 {i} の展開サイズ不一致")
                raw = lz4_decompress(f.read(cs), us)
                if zlib.crc32(raw) != crcs[i]:
                    raise RuntimeError(f"保存検証に失敗: 記録 {i} の内容が一致しません")
            if f.read(1):
                raise RuntimeError("保存検証に失敗: 末尾に余分なデータ")


# ----------------------------------------------------------------------------
# 名前データベース（tables/ があれば名前を引く。無い/列違いでも落ちない）
# ----------------------------------------------------------------------------
class NameDB:
    def __init__(self, base_dir=None):
        self.cube_name = {}
        self.cube_solid = {}
        dirs = []
        if base_dir:
            dirs.append(os.path.join(base_dir, "tables"))
        dirs.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "tables"))
        dirs.append(os.path.join(os.getcwd(), "tables"))
        self.ok = False
        for d in dirs:
            if os.path.isdir(d):
                try:
                    self._load(d)
                    self.ok = bool(self.cube_name)
                except Exception:
                    self.cube_name.clear(); self.cube_solid.clear()
                if self.ok:
                    break

    @staticmethod
    def _tsv(d, name):
        import csv
        p = os.path.join(d, name + ".tsv")
        if not os.path.exists(p):
            return None
        with open(p, encoding="utf-8", errors="replace", newline="") as f:
            return list(csv.DictReader(f, delimiter="\t"))

    @staticmethod
    def _int(v, default=0):
        try:
            return int(str(v).strip())
        except (ValueError, TypeError):
            return default

    def _load(self, d):
        cubes = self._tsv(d, "master_cube")
        items = self._tsv(d, "master_item")
        texts = self._tsv(d, "system_texts")
        icube = self._tsv(d, "master_item_cube")
        if not (cubes and items and texts and icube):
            return
        text_by_id = {self._int(r.get("text_id"), -1): r for r in texts}
        item_by_id = {self._int(r.get("item_id"), -1): r for r in items}
        cube2item = {self._int(r.get("cube_id"), -1): self._int(r.get("item_id"), -1) for r in icube}
        for r in cubes:
            cid = self._int(r.get("cube_id"), -1)
            if cid < 0:
                continue
            self.cube_solid[cid] = r.get("is_solid", "0") == "1"
            it = item_by_id.get(cube2item.get(cid))
            if not it:
                continue
            tx = text_by_id.get(self._int(it.get("name_text_id")))
            if tx:
                nm = tx.get("text_ja") or tx.get("text_en") or ""
                if nm:
                    self.cube_name[cid] = nm

    def name(self, cid):
        return self.cube_name.get(cid)


# ----------------------------------------------------------------------------
# 色・画像
# ----------------------------------------------------------------------------
_PALETTE = {
    0: (0, 0, 0), 23: (130, 130, 130), 1: (134, 96, 67), 2: (170, 140, 90),
    3: (95, 159, 53), 4: (60, 170, 80), 5: (150, 170, 70), 78: (70, 70, 70),
    27: (110, 80, 50), 80: (240, 240, 255), 9: (80, 80, 90), 69: (120, 90, 60),
}


def _color(cid):
    if cid in _PALETTE:
        return _PALETTE[cid]
    h = (cid * 2654435761) & 0xFFFFFF
    return (max(40, h & 0xFF), max(40, (h >> 8) & 0xFF), max(40, (h >> 16) & 0xFF))


def _render(ids, path, bg=(20, 20, 30)):
    """ids[z,x] を PNG に（負の値は背景色）。PIL が無ければ PPM。"""
    h, w = ids.shape
    lut = np.zeros((N_IDS, 3), dtype=np.uint8)
    for c in range(N_IDS):
        lut[c] = _color(c)
    img = lut[np.clip(ids, 0, N_IDS - 1)]
    img[ids < 0] = bg
    try:
        from PIL import Image
        Image.fromarray(img, "RGB").save(path)
    except ImportError:
        path = os.path.splitext(path)[0] + ".ppm"
        with open(path, "wb") as f:
            f.write(f"P6\n{w} {h}\n255\n".encode())
            f.write(img.tobytes())
    return path


# ----------------------------------------------------------------------------
# CLI
# ----------------------------------------------------------------------------
def _out_path(src, out):
    if out:
        return out
    root, ext = os.path.splitext(src)
    return root + ".edited" + (ext or ".sav")


def _state(v):
    return int(v, 0) if isinstance(v, str) else int(v)


def _save(w, dst):
    size, rc, ru = w.save(dst)
    print(f"保存: {dst} ({size:,d}B)  再圧縮 {rc} 記録 / 元データ再利用 {ru} 記録  [再読み込み検証 OK]")


def cmd_check(path):
    print(f"ファイル: {path}  {os.path.getsize(path):,d}B")
    w = World.load(path)
    print(f"  記録数: {len(w.records_meta)}（FrELaIcP 形式 OK）")
    print(f"  WLDB ver={w.version}  展開後 {len(w._buf):,d}B  ヘッダ total={w.total:,d}")
    if w.total != len(w._buf) + WLDB_HEAD:
        print(f"  ※ total と実サイズが想定(+24)と違います（動作には影響しないことが多い）")
    print(f"  キューブ配列 {CUBE_BYTES:,d}B / 末尾 {len(w.trailer):,d}B")
    if w.variable:
        print(f"  ※ 一部のチャンクのヘッダに追加データがあります（{len(w.extras)} 箇所）。読み書き可能（追加データは原本のまま保持）")
        for j, ln, head in w.extras[:10]:
            cz, cx = divmod(j, GRID)
            print(f"     チャンク {j} (cx={cx}, cz={cz}; x={cx*16}.., z={cz*16}..) のヘッダに追加 {ln:,d}B: {head.hex()}")
    cnt = w.count_ids()
    print(f"  使われている cube_id: {int((cnt > 0).sum())} 種類（最大ID {int(np.nonzero(cnt)[0].max())}、256以上のID: {int(cnt[256:].sum()):,d} セル）")
    print(f"  LZ4 モジュール: {'あり（編集・保存OK）' if _lz4block else 'なし（閲覧のみ。編集には pip install lz4）'}")
    print(f"  名前表(tables): {'読み込めました' if NameDB().ok else '見つからない/読めない（名前なしで動作）'}")
    print("  → 読み込みは正常です")


def cmd_info(path):
    w = World.load(path)
    db = NameDB()
    print(f"{path}: WLDB ver={w.version} total={w.total:,d} 記録数={len(w.records_meta)}")
    print(f"  世界: X={WORLD_X} Y={WORLD_Y} Z={WORLD_Z} チャンク={NCHUNKS} ({GRID}x{GRID})")
    print(f"  キューブ={CUBE_BYTES:,d}B 末尾={len(w.trailer):,d}B")
    cnt = w.count_ids()
    order = np.argsort(-cnt)
    print("  上位 cube_id:")
    for cid in order[:20]:
        if cnt[cid] == 0:
            break
        print(f"    id {int(cid):4d}: {int(cnt[cid]):>12,d}  {db.name(int(cid)) or ''}")


def cmd_get(path, x, y, z):
    w = World.load(path)
    cid, st = w.get_block(int(x), int(y), int(z))
    print(f"({x},{y},{z}) cube_id={cid} state={st}  {NameDB().name(cid) or ''}")


def cmd_set(path, x, y, z, cid, state, out):
    w = World.load(path)
    x, y, z, cid, state = int(x), int(y), int(z), int(cid), _state(state)
    old = w.get_block(x, y, z)
    w.set_block(x, y, z, cid, state)
    print(f"({x},{y},{z}): {old} -> ({cid},{state})")
    _save(w, _out_path(path, out))


def cmd_fill(path, x0, y0, z0, x1, y1, z1, cid, state, out):
    w = World.load(path)
    n = w.fill(int(x0), int(y0), int(z0), int(x1), int(y1), int(z1), int(cid), _state(state))
    print(f"{n:,d} セルを cube_id={cid} で塗りました")
    _save(w, _out_path(path, out))


def cmd_replace(path, old, new, out):
    w = World.load(path)
    n = w.replace_id(int(old), int(new))
    print(f"cube_id {old} -> {new}: {n:,d} セル置換")
    _save(w, _out_path(path, out))


def cmd_names(path):
    w = World.load(path)
    db = NameDB()
    cnt = w.count_ids()
    for cid in np.argsort(-cnt):
        if cnt[cid] == 0:
            break
        print(f"  id {int(cid):4d}: {int(cnt[cid]):>12,d}  {db.name(int(cid)) or '(名前なし)'}")


def cmd_map(path, out):
    w = World.load(path)
    _, ids = w.heightmap()
    dst = _render(ids, out or "top.png")
    print(f"地形図を書き出しました: {dst}  ({WORLD_X}x{WORLD_Z})")


def cmd_slice(path, y, out):
    w = World.load(path)
    y = int(y)
    if not (0 <= y < WORLD_Y):
        raise IndexError(f"y は 0..{WORLD_Y-1}")
    dst = _render(w.layer(y).astype(np.int16), out or f"y{y}.png")
    print(f"高さ {y} の断面を書き出しました: {dst}  ({WORLD_X}x{WORLD_Z})")


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return
    cmd = argv[1]
    a = argv[2:]
    out = None
    if "-o" in a:
        i = a.index("-o")
        if i + 1 >= len(a):
            print("エラー: -o の後に出力ファイル名が必要です")
            return
        out = a[i + 1]
        a = a[:i] + a[i + 2:]
    try:
        if cmd == "check" and len(a) >= 1:
            cmd_check(a[0])
        elif cmd == "info" and len(a) >= 1:
            cmd_info(a[0])
        elif cmd == "get" and len(a) >= 4:
            cmd_get(*a[:4])
        elif cmd == "set" and len(a) >= 5:
            cmd_set(a[0], a[1], a[2], a[3], a[4], a[5] if len(a) >= 6 else 0, out)
        elif cmd == "fill" and len(a) >= 8:
            cmd_fill(*a[:8], a[8] if len(a) >= 9 else 0, out)
        elif cmd == "replace" and len(a) >= 3:
            cmd_replace(a[0], a[1], a[2], out)
        elif cmd == "names" and len(a) >= 1:
            cmd_names(a[0])
        elif cmd == "map" and len(a) >= 1:
            cmd_map(a[0], out)
        elif cmd == "slice" and len(a) >= 2:
            cmd_slice(a[0], a[1], out)
        else:
            print(__doc__)
    except MemoryError:
        print("エラー: メモリ不足です（展開後 約310MB + 作業領域が必要）。他のアプリを閉じて再実行してください")
    except (IndexError, ValueError, RuntimeError, OSError) as e:
        print(f"エラー: {e}")


if __name__ == "__main__":
    main(sys.argv)
