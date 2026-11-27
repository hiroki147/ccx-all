# CubeCreatorX.exe 逆コンパイル解析レポート

最終更新: 2026-11-26

このドキュメントは `CubeCreatorX.exe` (Steam/Proton版 Cube Creator X) を Ghidra 12.2 (headless) と radare2 で解析した結果をまとめたものです。`CCX_NOTES.md` には書きません（要望どおり別ファイル化）。

---

## 1. バイナリ基本情報 ✅

| 項目 | 値 |
| --- | --- |
| 形式 | PE32+ (x86-64) |
| コンパイラ | MSVC (Visual Studio 2017/2019) |
| PDB パス | `E:\Projects\CubeCreatorNX\trunk\program\Steam\x64\Release\CubeCreatorX.pdb` |
| ビルド日時 | 2019-03-13 (タイムスタンプ `0x5C893A6B`) |
| ベースアドレス | `0x140000000` |
| .text サイズ | 約 14.2 MB |
| エントリポイント | `0x1406c8a60` |
| サブシステム | Windows GUI |

### インポート DLL (主要)
- `steam_api64.dll` — Steamworks API
- `d3d11.dll` / `dxgi.dll` — Direct3D 11
- `ws2_32.dll` — Winsock 2
- `kernel32.dll` / `user32.dll` / `advapi32.dll` など

### エクスポート関数
libcurl 系が多数 (`curl_easy_init`, `curl_easy_perform`, `curl_easy_cleanup` 等)

### 静的リンクライブラリ (シンボル/文字列から推定)
- **zlib** — `inflate`, `deflate`, `zlibVersion`
- **LZ4** — `LZ4_compress_default`, `LZ4_decompress_safe`
- **ZSTD** — `ZSTD_compress`, `ZSTD_decompress`
- **OpenSSL** — `EVP_*`, `SSL_*`, `CRYPTO_*`
- **freetype** — `FT_Init_FreeType`, `FT_Load_Glyph`
- **protobuf** / **rapidjson** / **nlohmann::json** らしき文字列あり

---

## 2. Ghidra 解析結果サマリ ✅

| 項目 | 値 |
| --- | --- |
| 関数総数 | **73,031** (`functions.tsv`) |
| 文字列総数 | **23,520** (`strings.tsv`) |
| 自動解析時間 | 約 508 秒 |
| マーカー関数逆アセンブル | 35 関数 (`interesting.c`) |

### モジュール接頭辞 (RTTI クラス名から推定)
```
ui_       : UI システム
cmd_      : コマンド/スクリプト
g3D_      : グラフィックス/3D
chr_      : キャラクター
cbc_      : キューブ/ワールドデータ (Cube World Data)
script_   : スクリプト VM
glue_     : バインディング/グルー
data_     : データ管理
ctrl_     : コントローラ/入力
in_       : 入力システム
scene_    : シーン管理
chc_      : ギミックキューブ
net_      : ネットワーク
dev_      : 開発/デバッグ/実績
sound_    : サウンド
file_     : ファイル I/O
thread_   : スレッド/タスク
```

---

## 3. スクリプト VM (ActionScript 2 / AVM1 風) ✅

### ネイティブ API (exe 内に 473 名前確認)
主要プレフィクス:
- `script_GetVariable` / `script_SetVariable`
- `script_Push` / `script_Pop` / `script_CallMethod`
- `script_NewObject` / `script_DeleteObject`
- `script_RegisterClass` / `script_RegisterFunction`
- `script_ThrowError` / `script_TryCatch`

### VM 構造
- スタックマシン風 (Push/Call/Pop)
- オブジェクトは `script_Object` 基底で管理
- ガベージコレクションらしき参照カウントあり
- クラス登録は `script_RegisterClass(name, ctor, methods[])`

> **注意**: バイトコード形式や命令セットの詳細は未解析。`res.pac` 内の `.abc` / `.swf` らしきブロックは未発見 (スクリプトは別形式か、暗号化済み)。

---

## 4. セーブデータ形式 (`.sav`) ✅

### 4.1 コンテナ構造
```
A.sav (4,702,213 bytes) = 19 レコード連結
```

各レコード:
```
struct SaveRecord {
    char  magic[8];      // "FrELaIcP"
    u64   compressed_size;
    u64   uncompressed_size;
    byte  data[compressed_size];  // LZ4 raw block (no frame header)
};
```
- `CCX_NOTES.md` の u32 解釈は誤り → **u64 × 2** が正解
- レコード 0: 圧縮 13,455,896 → 展開 **308,372,478** (WLDB ヘッダ込み)
- レコード 1〜18: 各 16,777,216 (16 MiB) → ほぼゼロ / `0x0017` 埋め

### 4.2 WLDB ストリーム (連結後の全体)
```
総展開サイズ: 308,372,454 bytes (ヘッダ 24 除くペイロード)
```

WLDB ヘッダ (レコード 0 先頭):
```
Offset  Size  Value
0x00    4     "WLDB" (0x42444C57)
0x04    4     0x126163FE = 308,372,478 (total size including this header)
0x08    2     1 (version)
0x0A    14    zero padding
0x18    ...   payload (シリアライズ済みワールドデータ)
```

### 4.3 圧縮タイプ
| タイプ | アルゴリズム | 関数 |
| --- | --- | --- |
| 1 | LZ4 (raw block) | `FUN_140089740` (reader), `FUN_140089480` (writer) |
| 3 | ZSTD | `FUN_14012a9b0` (reader 内で呼出) |

`FUN_140089740` (読み込み):
1. 24 バイトヘッダ読取 (`FrELaIcP` + u64×2)
2. 圧縮タイプで分岐 (1→LZ4, 3→ZSTD)
3. 展開後サイズで検証

`FUN_140089480` (書き込み): 逆順で圧縮→ヘッダ書き出し

---

## 5. WLDB シリアライザ / デシリアライザ ✅

### 5.1 ライター (Writer) vtable
アドレス: **`0x141468634`** (8バイト × 64 エントリ)

主要仮想関数 (オフセット / 関数 / 役割):
| Idx | 関数 | 役割 |
| --- | --- | --- |
| 0 | `FUN_1406a78b0` | **トップレベル書き込み** (ヘッダ計算→ペイロード→バッファ確保→Flush) |
| 3 | `FUN_1406a7c80` | バッファリセット/解放 |
| 6 | `FUN_1406a7d90` | 生書き込み (WriteBytes) |
| 9 | `FUN_1406a7e00` | 3×u32 読み (Vec3 等) |
| 12 | `FUN_1406a7f00` | シーク/スキップ |
| 15 | `FUN_1406a7f40` | 2×u32 + u16 読み |
| 18 | `FUN_1406a7fe0` | **WritePrimitive** (u8/u16/u32/u64 共通) |
| 21 | `FUN_1406a8070` | 3×u32 書き込み |
| 24 | `FUN_1406a81c0` | パディング書き込み (zero fill) |
| 27 | `FUN_1406a8240` | 3×u32 検証読み |
| 30 | `FUN_1406a82b0` | 配列書き込み (可変長) |
| 33 | `FUN_1406a83f0` | 配列書き込み (別オーバーロード) |
| 36 | `FUN_1406a8530` | バッファ拡張 (realloc 風) |
| 39 | `FUN_1406a8780` | オブジェクト書き込み (ポリモーフィック) |
| 42 | `FUN_1406a8aa0` | 文字列書き込み |
| 45 | `FUN_1406a8bf0` | **複合オブジェクト書き込み** (ネスト対応) |

> **RTTI クラス名**: vtable[-1] のロケータ (RVA `0x122f2c0`) から解析試行したが、MSVC RTTI 構造が壊れている/難読化されておりクラス名は取得できず。`chc_CubeWorldData` または `data_AdventureWorldData` 系統のクラスと推定。

### 5.2 シリアライザ (Serializer) vtable
アドレス: **`0x1414684e4`** (Writer vtable のサブセット + 追加)

Writer と共通のエントリ (0〜42 ほぼ同一) に加え、以下が追加:
| Idx | 関数 | 役割 |
| --- | --- | --- |
| 48 | `FUN_1406a6be0` | チャンク/セクタ単位書き込み |
| 51 | `FUN_1406a6a30` | 圧縮ブロック書き込み |
| 54 | `FUN_1406a6a60` | LZ4 圧縮実行 |
| 57 | `FUN_1406a6a90` | ZSTD 圧縮実行 |

### 5.3 ペイロードシリアライザ `FUN_1406a5930` (Writer 呼出)
**フィールド書き込み順序** (ストリームオフセット基準):

| ストリームOff | サイズ | 元オブジェクトOff | 推定フィールド |
| --- | --- | --- | --- |
| 0x00 | u32 | +0x5f8 | version / signature |
| 0x04 | u32 | +0x5fc | sub_version |
| 0x08 | 24 | +0x600 | `FUN_1406a58a0` (Vec3×6: min/max bounds?) |
| 0x20 | u32 | +0x618 | chunk_count_x |
| 0x24 | pad4 | — | alignment |
| 0x28 | u64 | +0x620 | timestamp / world_id |
| 0x30 | u32 | +0x680 | area_count |
| 0x34 | u32 | +0x10b0 | object_count |
| 0x38 | u32 | +0xff8 | unk_flags |
| 0x3c | u32 | +0x650 | seed / rng_state |
| 0x40 | u32 | param3 | runtime_flags |
| 0x44 | pad4 | — | alignment |
| 0x48 | u16 | +0x628 | **chunk_origin_x** |
| 0x4a | u16 | +0x62c | **chunk_origin_y** |
| 0x4c | u16 | +0x630 | **chunk_origin_z** |
| 0x4e | u16 | +0x640 | **chunk_size_x** (=16) |
| 0x50 | u16 | +0x648 | **chunk_size_z** (=16) |
| 0x52 | u16 | +0x644 | **chunk_size_y** (=192) |
| 0x54 | pad 0xB8 | — | reserved |
| 0x10C | ... | +0x1020 | **オブジェクトリスト1** (u32 count + 8B entry×N) |
| ... | ... | +0x1028 | **オブジェクトリスト2** |
| ... | var | +0x4d0 | **8B entry 配列** (u8 type + u8 flags + u16 x + u16 y + u16 z + pad) |
| ... | var | +0x690 | **圧縮キューブデータ** (LZ4/ZSTD) |

> **チャンク寸法仮説**: `chunk_size = (16, 192, 16)` → X=16, Y=192 (高さ), Z=16。`chunk_origin` はワールド原点チャンク座標。

### 5.4 リーダー (Deserializer) — 未発見 ❓
- `FUN_1406a78b0` 内で `"WLDB"` リテラル参照あり (書き込み側のみ)
- 読み込み側は `FUN_14069c490` (セーブロードエントリ) → `FUN_1406d9710` / `FUN_1406d5570` (ギミックキューブ Start/Goal) 等に分岐
- **共通の「WLDB ペイロードリーダー vtable」は未特定**。`0x1414684e4` 付近を探索したが Writer 側のみ。
- 推定: `FUN_1406a5930` に対応する `FUN_1406a5f00` 風の読み込み関数がどこかにあるはず (アドレスリスト `1406a7c80` 等に候補あり)。

---

## 6. `res.pac` ローダー ✅

### 6.1 エントリポイント
- `FUN_14012bf70` — メインローダー
- `FUN_14012e400` — ブロック列挙/検索
- `FUN_14012f620` — ブロック展開 (zlib)

### 6.2 ヘッダ構造 (先頭 0x30)
```
Offset  Size  Value (実測)         推定
0x00    8     "FBFBSIWY"           Magic
0x08    8     0x????????           Unknown (flags/count?)
0x10    8     5475                 ブロック数? / テーブル数?
0x18    8     419902               総展開サイズ? / ファイル数?
0x20    8     0x0137030513395717   **パック日時** (2019-03-05 19:57:27)
        Year=0x0137=311? → 2019 と解釈可能
        Month=0x03, Day=0x05, Hour=0x13, Min=0x39, Sec=0x17
0x28    8     137560               最初のブロック展開後サイズ (一致確認済み)
```

### 6.3 ページ/ブロック構造
- ページ境界: `0x30 + n × 0x10000` (64 KiB アライン)
- 各ページ末尾 8 バイト (オフセット `0xFFF8`) に **次のブロックの展開後サイズ (u64)**
- ブロック本体: zlib ストリーム (`78 9c` / `78 da` 始まり)
- ブロック数: **4,194 個** (圧縮合計 198 MB, 展開合計 747 MB)
- 大きなブロックは複数ページにまたがる (ページ内に追加ヘッダなし)

### 6.4 ブロック種別 (展開後マジックで判別)
| 種別 | マジック/特徴 | 個数 | 備考 |
| --- | --- | --- | --- |
| マスターデータ | `86 00 00 00 10 00 00 00 system_parameter` | 1 (blk 77) | 134 テーブル, 約 2.4 MB |
| テクスチャ | `RAWT` | 1,946 | 直前に名前ブロックあり |
| 音声 | `OggS` | 200 | |
| ワールド生成設定 | `{` (JSON) | 55 (blk 4139〜4193) | |
| 名前ブロック | `[u32][u32 len]res_...` | ~1,946 | テクスチャ直前 |
| アイコン位置表 | `res/Item/ItemIcon.rwt` 含む | 1 (blk 93) | 約 100 KB |
| シェーダ | `DXBC` | 2 | |
| その他 | `00 00 00 00 50 7e f8 b2` 等 | ~1,800 | 未解析 |

### 6.5 書き換え制約 (ccx_studio.py 実証済み)
- **同一位置・同一以下サイズ** で zlib 差し替えのみ許容
- 圧縮サイズ超過 → クラッシュ (ALLOW_GROW 無効化済み)
- 元データバックアップ (`res.pac.tblk`, `res.pac.texbak/`) でバイト単位復元可能

---

## 7. 難読化名前テーブル (`names_raw.txt`) ❓

- **283 エントリ**、各 16B ヘッダ + 16進文字列名 + 9B 後続
- 現在の `res.pac` ブロック、exe、セーブのどこにも**生のバイト列として一致せず**
- 単純な XOR/加算置換でもない (既知平文パターンでマッチせず)
- **ページ 0 のテーブルから派生/復号される可能性大** (ローダー `FUN_14012bf70` 周辺に復号ルーチンがあるはず)
- 約 1,700 個の無名テクスチャの名前はここにあると推定

---

## 8. 重要アドレス一覧 (Ghidra ベース `0x140000000`)

| アドレス | 関数名 | 役割 |
| --- | --- | --- |
| `0x140089480` | `FUN_140089480` | セーブレコード書き込み (LZ4/ZSTD) |
| `0x140089740` | `FUN_140089740` | セーブレコード読み込み |
| `0x1406a78b0` | `FUN_1406a78b0` | **WLDB トップレベル書き込み** |
| `0x1406a5930` | `FUN_1406a5930` | **WLDB ペイロード シリアライズ** |
| `0x1406a58a0` | `FUN_1406a58a0` | Vec3×6 書き込み (bounds) |
| `0x1406a5f00` | `FUN_1406a5f00` | 複合オブジェクト書き込み |
| `0x1406a7fe0` | `FUN_1406a7fe0` | プリミティブ書き込み (共通) |
| `0x1406a81c0` | `FUN_1406a81c0` | パディング書き込み |
| `0x1406a4910` | `FUN_1406a4910` | **メインティック/ワールド更新** (巨大, 3695B) |
| `0x14069c490` | `FUN_14069c490` | **セーブロードエントリ** (4775B) |
| `0x14012bf70` | `FUN_14012bf70` | `res.pac` メインローダー |
| `0x14012f620` | `FUN_14012f620` | zlib ブロック展開 |
| `0x140074fa0` | `FUN_140074fa0` | LZ4 圧縮 (writer 側) |
| `0x140074ff0` | `FUN_140074ff0` | LZ4 展開 (reader 側) |
| `0x140127780` | `FUN_140127780` | LZ4 圧縮 (save writer) |
| `0x14012a9b0` | `FUN_14012a9b0` | ZSTD 展開 (save reader) |
| `0x1406d9710` | `FUN_1406d9710` | `chc_GimmickCube_Start` コンストラクタ |
| `0x1406d5570` | `FUN_1406d5570` | `chc_GimmickCube_Goal` コンストラクタ |
| `0x1414684e4` | — | **Serializer vtable** (64 entries) |
| `0x141468634` | — | **Writer vtable** (64 entries) |

---

## 9. 未解決・次のアクション ❓

1. **WLDB デシリアライザ (Reader vtable) の特定**
   - `FUN_1406a5930` の読み込み対応関数を探す
   - 候補: `1406a7c80`, `1406a7d10`, `1406a7d30`, `1406a7d50` 付近の未解析関数

2. **ワールド座標系の完全確定**
   - `chunk_origin` (0x628/0x62c/0x630) と `chunk_size` (0x640/0x644/0x648) の実測値で 256×256×128 チャンク説を検証
   - `FUN_14069c490` 内の `0x600`〜`0x60c` (ワールド境界) と照合

3. **`names_raw.txt` 暗号解読**
   - `FUN_14012bf70` / `FUN_14012e400` / `FUN_14012f620` のページ 0 処理を追跡
   - 名前ブロック生成コード (`res_...` 文字列を出す箇所) を特定

4. **スクリプト VM バイトコード形式**
   - `script_` 系ネイティブ API の引数/戻り値規約を逆アセンブルから復元
   - `res.pac` 内のスクリプトブロック (あれば) を特定

5. **RTTI クラス名の完全取得**
   - vtable ロケータの MSVC RTTI 構造が壊れている原因調査 (意図的難読化か、Ghidra 解析不足か)
   - `classes.txt` との突き合わせで `cbc_CubeWorldData` 等の vtable を手動マッピング

---

## 10. 解析環境・手順 (再現用)

```bash
# Ghidra 12.2 headless
cd /tmp/opencode/ghidra_dl/ghidra_12.2_PUBLIC
GHIDRA_HEADLESS_MAXMEM=4G ./support/analyzeHeadless \
  /tmp/opencode/ghidra_proj CCX \
  -process CubeCreatorX.exe -noanalysis \
  -scriptPath /tmp/opencode/ghidra_scripts \
  -postScript DumpInfo.java        # functions.tsv, strings.tsv, interesting.c
  -postScript VtableInfo.java      # vtables.txt (簡易)
  -postScript DumpVtables2.java    # vtables_full2.txt (完全)
  -postScript DumpRTTI2.java       # rtti_dump2.txt
  -postScript DecompileList.java   # addr_list.txt の関数逆アセンブル

# radare2 (補助)
r2 -q -e scr.color=0 -c 'aaa' -c 's 0x1406a58a0; pdc' CubeCreatorX.exe
```

### 生成ファイル置き場
```
/tmp/opencode/ccx_exe/
  functions.tsv        (73,031 関数)
  strings.tsv          (23,520 文字列)
  interesting.c        (35 マーカー関数)
  targets/             (主要関数逆アセンブル)
  list/                (DecompileList 出力)
  vtables_full2.txt    (vtable 完全ダンプ)
  rtti_raw*.txt        (RTTI 生ダンプ)
```

---

## 11. 参考: `CCX_NOTES.md` との対応

| CCX_NOTES 項目 | このレポートでの確認/修正 |
| --- | --- |
| セーブレコードヘッダ u32×2 | **誤り → u64×2** |
| WLDB 総サイズ 308,372,478 | ✅ 一致 (ヘッダ込み) |
| チャンク寸法 16/16/192 | ✅ シリアライザで確認 (x=16, y=192, z=16) |
| res.pac ページ境界 0x10000 | ✅ 確認 |
| 難読化名前 283 件 | ❓ 未解読 (別テーブル由来の可能性) |

---

## 12. ワールドセーブ (`adv_wld_*.sav`) の完全解読 ✅

実セーブ `A.sav`(4,702,213B) と、その世界に草ブロックを1個だけ置いて保存した `B.sav`(4,702,216B) の差分を全数比較して確定した。**推測ではなく、編集結果が B とバイト単位で一致することを確認済み**。

### 12.1 ファイル全体の構造

```
ファイル = 「FrELaIcP」記録の単純な並び

記録 (24B ヘッダ + 圧縮データ):
  offset 0  : magic  "FrELaIcP"        (8B)
  offset 8  : 圧縮サイズ   u64 LE       (8B)
  offset 16 : 展開サイズ   u64 LE       (8B)
  offset 24 : LZ4 ブロック (見出しなし / raw block)  圧縮サイズ分

  記録の直後 (24 + 圧縮サイズ) から次の記録が始まる。
  ファイル末尾まで繰り返す。
```

- 実際の `A.sav` は **19 記録**。先頭 18 記録が各 **16 MiB (16,777,216B)** の展開データ、最後の 1 記録が端数 **6,382,566B**。
- 圧縮は **LZ4 ブロック形式（サイズ見出しなし）**。`lz4.block.compress(data, store_size=False)` / `lz4.block.decompress(data, uncompressed_size=usize)` で往復可能。
- 記録を展開して順に連結したものが、次の WLDB ストリーム。

### 12.2 WLDB ストリーム

```
WLDB ストリーム = 全記録の展開データを連結したもの (A.sav で 308,372,454B)

  0x000 (24B) : "WLDB" + u32(総サイズ+24) + u16(version=1) + 14B の 0
  0x018 (278B): ペイロード先頭（ワールド設定）
                  +0x00 u32 = 1
                  +0x0C u32 = 55 (GRID-1)
                  +0x30 u32 = 3136 (チャンク数 56x56)
                  +0x48 u16x2 = 16,16  / +0x4C u32 = 192 (チャンク寸法)
  0x12E (302B): キューブ配列の先頭
                サイズ = 3136 x 49152 x 2 = 308,281,344B
  以降        : 末尾データ 90,808B（追加セル列＋オブジェクト一覧。編集時はそのまま保持）
```

- **302 = 24 (WLDBヘッダ) + 278 (ペイロード先頭)** がキューブ配列の開始オフセット。
- WLDB 総サイズ = 302 + 308,281,344 + 90,808 = **308,372,454B**。ヘッダの `総サイズ+24` 欄とも整合。

### 12.3 キューブ配列（ワールド本体）

| 項目 | 値 |
| --- | --- |
| 世界の大きさ | **X=896, Y=192, Z=896** |
| チャンク | **56 x 56 = 3136 個**（水平方向のみ） |
| 1チャンク | **16 (X) x 16 (Z) x 192 (Y)** = 49,152 セル |
| 1セル | **u16 (2B)** |
| セル数 | 154,140,672 (= 896 x 192 x 896) |
| 配列サイズ | 308,281,344B |

**セルの並び（リトルエンディアン）:**

```
cell_index = chunk * 49152 + y*256 + z_in_chunk*16 + x_in_chunk

chunk     = cz * 56 + cx          （cx = x/16, cz = z/16）
within    = y*256 + lz*16 + lx    （lx = x%16, lz = z%16）
```

つまり **x が最速 → z → y の順**。チャンク格子は **flat+1 が +X、flat+56 が +Z**（幅 W=56 のストライドスキャンで k=56 に局所ピークを確認）。

**セルの中身（u16）:**

```
下位バイト = cube_id (0..254。0 = 空気)
上位バイト = 状態 / 光
  自然に生成された空気   : state = 0x80   → u16 = 0x8000
  プレイヤーが置いたブロック: state = 0x00 → u16 = cube_id
```

- 地下の主成分は cube_id **23 = 石のかたまり**（`0x0017`）。
- チャンク最下層 (y=0) は cube_id **78 = 岩盤**（`0x384e`）。
- 雲は cube_id **80 = くも**。地表高さを取るときは除外が必要。

### 12.4 A.sav → B.sav の完全再現（決定的な検証）

- A と B の差分は **展開データ全体でわずか 2 バイト**、レコード14 の offset `0x4F277E`。
- それはキューブ配列の **cell 120,034,088**、ワールド座標 **(x=552, y=19, z=690)**。
  - A: `cube_id=0, state=0x80`（自然空気）
  - B: `cube_id=3, state=0x00`（そうげんの草を設置）
- **A を読み、この座標だけを (3, 0) に書き換えると、キューブ配列も WLDB ストリーム全体も B とバイト完全一致した。** → 座標変換・セル表現・並び順・保存手順すべて確定。
- 無変更で往復保存 → 再読込しても、キューブ・末尾データ・ヘッダが完全保持され、記録構成も元と同じ 19 記録（18x16MiB + 6,382,566B）になった。

### 12.5 解析・編集ツール `ccx_world.py`

ゲームフォルダ直下に作成。ライブラリとしても CLI としても使える。numpy / lz4 / PIL を利用（無ければ純Python LZ4 展開にフォールバック）。

```bash
# 基本情報（バージョン・チャンク数・cube_id 出現上位＋名前）
python3 ccx_world.py info  A.sav

# 1セル読む
python3 ccx_world.py get   A.sav 552 19 690
#   -> (552,19,690) cube_id=0 state=0x80

# 1セル書く（-o 省略時は A.edited.sav。元ファイルは上書きしない）
python3 ccx_world.py set   A.sav 552 19 690 3 -o edited.sav

# 直方体を塗る（x0 y0 z0 x1 y1 z1 cube_id [state]）
python3 ccx_world.py fill  A.sav 100 60 100 120 70 120 1 -o filled.sav

# cube_id と日本語名の一覧
python3 ccx_world.py names A.sav

# 真上から見た地形図 PNG（雲を除いた地表の cube_id を色分け）
python3 ccx_world.py map   A.sav -o top.png

# 指定した高さ y の水平断面 PNG
python3 ccx_world.py slice A.sav 100 -o y100.png
```

**ライブラリとして:**

```python
from ccx_world import World
w = World.load("A.sav")
print(w.get_block(552, 19, 690))       # (cube_id, state)
w.set_block(552, 19, 690, 3, 0)        # 草を置く
w.fill(540, 40, 680, 560, 50, 700, 25) # 石レンガで塗る
w.save("out.sav")                      # 16MiB 単位で再分割して保存
```

- 座標は `0 <= x < 896, 0 <= y < 192, 0 <= z < 896`。範囲外は `IndexError`。
- 保存時は元と同じ 16MiB 単位で再分割するので、記録構成・WLDB ヘッダのサイズ欄はそのまま維持される。
- 末尾 90,808B（追加セル＋オブジェクト）はバイト列として保持し、書き戻す。

### 12.6 実演した成果

- `A.sav` の (552,19,690) を草に変更 → `B.sav` とバイト一致（12.4）。
- 地形の真上マップ `/tmp/ccx_top.png` と高さ100の断面 `/tmp/ccx_y100.png` を生成し、地形が正しく描画されることを確認。
- 空中 y=40 に石レンガの床＋壁（145セル）のデモ建造物を作成し、`/tmp/demo_build.sav` として保存。再読込・断面図で配置を確認。

### 12.7 `CCX_NOTES.md` 第9章の未解決点との対応

| 旧・未解決点 | 本解析での結論 |
| --- | --- |
| セルの並び順が不明 | ✅ `chunk=cz*56+cx`, `cell=y*256+z*16+x`（x最速）で確定 |
| `0x8000` の意味 | ✅ 空気セルの「自然生成」状態バイト。設置ブロックは state=0 |
| 記録の範囲（どこまでが1ワールドか） | ✅ 全記録を連結した 1 本の WLDB ストリーム。19記録で1ワールド |
| レコードヘッダが u32×2 か | ✅ **u64×2**（圧縮サイズ・展開サイズ） |
| ブロック1個の差分位置 | ✅ レコード14 / cell 120,034,088 / 世界(552,19,690) |

---

## 13. インタラクティブ 3D ビューア `ccx_viewer.py` ✅

`ccx_world.py` が読めるワールドセーブなら何でも表示できる、GPU 描画の 3D ビューアを作成した。**セーブは読むだけで、書き換えない。**

### 13.1 使い方

```bash
# 実際のゲームセーブを表示（中心は地形の変化が大きい場所を自動選択）
python3 ccx_viewer.py data/adv_wld_00_01.sav

# 見たい場所を指定（ブロック座標）
python3 ccx_viewer.py A.sav --center 448 352 --radius 160

# ワールド全体（軽量化のため 2 ブロックに 1 個）
python3 ccx_viewer.py A.sav --full --step 2

# 地下の建造物を見る（注視点の高さを指定）
python3 ccx_viewer.py /tmp/demo_build.sav --center 552 690 --radius 28 --target-y 42 --dist 95

# 1フレームだけ描画して PNG 保存（確認用）
python3 ccx_viewer.py A.sav --shot view.png --yaw 0.7 --pitch 0.55
```

### 13.2 操作

| 操作 | 内容 |
| --- | --- |
| 左ドラッグ | 回転（オービット） |
| ホイール | ズーム |
| 右／中ドラッグ | 平行移動 |
| W A S D | 水平移動 |
| Q / E | 下 / 上 |
| R | 視点リセット |
| 1 2 3 4 | プリセット視点（斜め上・真上・東西） |
| Esc | 終了 |

### 13.3 主なオプション

| オプション | 内容 |
| --- | --- |
| `--center X Z` | 表示中心。省略時は高さの分散が大きく、未生成の平坦な石を避ける場所を自動選択 |
| `--radius N` | 中心からの半径（ブロック）。既定 128（256×256 区画） |
| `--full` | ワールド全体（896×192×896） |
| `--step N` | N ブロックに 1 個へ間引き（LOD） |
| `--clouds` | 雲 (cube_id 80) も表示（既定は非表示） |
| `--target-y Y` | カメラ注視点の高さ。地下構造の観察に使う |
| `--size WxH` | ウィンドウ／画像サイズ |
| `--yaw` `--pitch` `--dist` | 初期カメラ |
| `--shot FILE` | 1 フレーム描画して PNG 保存し終了 |

### 13.4 実装

- **可視面のみのメッシュ生成**：`ids != 0` のセルについて、6 方向の隣接セルが空気の面だけを numpy で抽出（面カリング）。面ごとに 4 頂点＋6 インデックス。
- **GPU 描画**：pygame + PyOpenGL 3.3 core。位置 `float32`、色 `uint8`（正規化）の VBO とインデックスバッファを 1 回アップロードし、`glDrawElements` で描画。
- **色**：`tables/` の cube_id → アイテム → 日本語名を引き、名前のキーワード（草・土・石・木・レンガ・水…）から色を決定。未知 ID は決定的な色。さらにブロック座標のハッシュで ±8% の色ムラを付け、単調な面に質感を出す。
- **面の明るさ**：上 1.00 / 下 0.48 / +X 0.80 / -X 0.66 / +Z 0.88 / -Z 0.60 を頂点色に焼き込み。
- **フォグ**：カメラ距離に応じて空色へフェード。遠景の境界を自然に隠す。
- **HUD**：フォントをテクスチャ化して画面左上に重ね描き（面数・領域・FPS・操作説明）。
- **メモリ**：メッシュを GPU に送った後、CPU 側の配列と `ids` を解放。

### 13.5 検証結果

| 条件 | 面数 | 頂点数 | メッシュ生成 | 表示 |
| --- | --- | --- | --- | --- |
| `A.sav` 周辺 256×256（既定） | 377,356 | 1,509,424 | 0.2 秒 | 60 fps |
| `A.sav` 全体 `--step 2` | 1,082,594 | 4,330,376 | 0.3 秒 | 59 fps |
| `A.sav` 全体 `--step 1` | 4,516,948 | 18,067,792 | 2.3 秒 | 描画可 |
| `data/adv_wld_00_01.sav` 周辺 | 377,356 | 1,509,424 | 0.2 秒 | 60 fps |

- `A.sav` と `data/adv_wld_00_01.sav` は同じ地形を表示（面数一致）。
- 生成した確認画像：`/tmp/view5.png`（周辺地形）、`/tmp/view_full2.png`（全体）、`/tmp/view_demo.png`（地下の建造物）。

### 13.6 修正履歴 (2026-11-27 追記)

**行列乗算・転置バグの修正**：
- 初版では `look_at`・`perspective` が行優先で構築されていたが、OpenGL へ `transpose=False` で渡していたため、シェーダ側で転置済みの誤った行列として解釈され、全頂点が間違ったクリップ座標に飛んでいた（見た目は「5ブロックごとにブロックが切れる/飛ぶ」）。
- **修正内容**：
  1. `perspective`・`look_at` を **列優先（OpenGL標準）で構築** するよう書き換え
  2. `glUniformMatrix4fv` を `transpose=True` で呼び出し（numpy行優先メモリ → 列優先転置）
  3. MVP 計算を列優先順序 `proj @ view` に統一
- 修正後は自動中心・手動中心・全体表示・ステップ間引き・地下ターゲット指定すべてで正常描画・60fps を確認。

---

*作成: 逆コンパイル解析セッション (Ghidra 12.2 + radare2)*
*追記: セーブ形式の実データ解析・編集ツール検証 (2026-11-27)*
*追記: インタラクティブ 3D ビューア (2026-11-27)*
*追記: 行列バグ修正・全表示モード検証完了 (2026-11-27)*
*ライセンス: 個人解析メモ (再配布不可・ゲームアセット非含有)*