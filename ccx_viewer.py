#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ccx_viewer.py - Cube Creator X ワールドのインタラクティブ 3D ビューア

  pygame + PyOpenGL で、ワールドセーブ (*.sav) を GPU 描画します。
  マウスで回転・ズーム・移動できます。元ファイルは読み込むだけです。

使い方:
  python3 ccx_viewer.py A.sav
  python3 ccx_viewer.py data/adv_wld_00_01.sav --center 552 690 --radius 160
  python3 ccx_viewer.py A.sav --full --step 2
  python3 ccx_viewer.py A.sav --shot view.png --yaw 0.7 --pitch 0.55 --dist 400

操作:
  左ドラッグ : 回転 (オービット)
  ホイール   : ズーム
  右/中ドラッグ : 平行移動
  W A S D    : 水平移動
  Q / E      : 下 / 上
  R          : 視点リセット
  1 2 3 4    : プリセット視点
  Esc        : 終了

オプション:
  --center X Z     表示中心（省略時は地形の変化が大きい場所を自動選択）
  --radius N       中心からの半径（ブロック数。既定 128）
  --full           ワールド全体を表示
  --step N         間引き（N ブロックに 1 個。軽量化。既定 1）
  --clouds         雲 (cube_id 80) も表示（既定は非表示）
  --target-y Y     カメラの注視点の高さ（省略時は地表の中央値）
  --size WxH       ウィンドウ/画像サイズ（既定 1280x800）
  --yaw/--pitch/--dist   初期カメラ
  --shot FILE      1フレーム描画して PNG 保存し終了（動作確認用）
"""
import os
import sys
import math
import time
import ctypes
import argparse

import numpy as np

from ccx_world import World, WORLD_X, WORLD_Y, WORLD_Z, CLOUD_ID, NameDB, N_IDS

# ---------------------------------------------------------------------------
# 色
# ---------------------------------------------------------------------------
_OVERRIDE = {
    0:  (0, 0, 0),
    1:  (134, 96, 67),      # 土
    2:  (170, 140, 90),     # こうやの土
    3:  (92, 160, 54),      # そうげんの草
    4:  (52, 168, 82),      # 南国の草
    5:  (150, 170, 70),     # こうやの草
    6:  (219, 205, 150),    # すな
    7:  (236, 231, 200),    # 白いすな
    9:  (140, 145, 155),    # ねんど
    23: (126, 126, 126),    # 石のかたまり
    24: (108, 108, 116),    # しき石
    25: (124, 124, 128),    # 石のレンガ
    26: (156, 82, 66),      # レンガ
    27: (112, 80, 48),      # 木
    48: (98, 98, 104),
    69: (116, 92, 62),      # ゲンブ岩
    72: (140, 135, 128),    # だいり石
    78: (52, 52, 58),       # 岩盤
    80: (246, 246, 255),    # くも
    85: (46, 46, 52),       # スミ
    89: (122, 116, 106),    # じゃり
    95: (58, 78, 150),      # ラピスラズリの入った石
    104: (156, 146, 126),   # 化石
}

# 名前に含まれる語 → 色 (上書きより弱い)
_WORDS = [
    ("草", (86, 158, 52)),
    ("土", (140, 100, 68)),
    ("砂", (220, 206, 152)),
    ("すな", (220, 206, 152)),
    ("木", (110, 78, 46)),
    ("レンガ", (158, 84, 66)),
    ("水", (60, 110, 200)),
    ("氷", (168, 214, 236)),
    ("雪", (240, 244, 250)),
    ("くも", (246, 246, 255)),
    ("雲", (246, 246, 255)),
    ("ダイヤ", (90, 220, 224)),
    ("ラピス", (60, 80, 160)),
    ("金", (222, 186, 80)),
    ("鉄", (150, 150, 156)),
    ("葉", (74, 148, 60)),
    ("花", (220, 120, 170)),
    ("スミ", (46, 46, 52)),
    ("ガラス", (190, 220, 230)),
    ("ランプ", (250, 226, 140)),
    ("ライト", (250, 226, 140)),
    ("ゲンブ", (116, 92, 62)),
    ("石", (128, 128, 128)),
]


def _fallback_color(cid):
    h = (cid * 2654435761) & 0xFFFFFF
    r = (h & 0xFF) | 0x30
    g = ((h >> 8) & 0xFF) | 0x30
    b = ((h >> 16) & 0xFF) | 0x30
    return (min(r, 230), min(g, 230), min(b, 230))


def build_color_lut():
    lut = np.zeros((N_IDS, 3), dtype=np.float32)
    db = NameDB()
    for cid in range(N_IDS):
        if cid == 0:
            lut[cid] = 0.0
            continue
        col = _OVERRIDE.get(cid)
        if col is None:
            nm = db.name(cid) or ""
            for word, wc in _WORDS:
                if word in nm:
                    col = wc
                    break
        if col is None:
            col = _fallback_color(cid)
        lut[cid] = (col[0] / 255.0, col[1] / 255.0, col[2] / 255.0)
    return lut


# ---------------------------------------------------------------------------
# メッシュ生成（可視面のみ）
# ---------------------------------------------------------------------------
_FACE_SHADE = {
    "+Y": 1.00,
    "-Y": 0.48,
    "+X": 0.80,
    "-X": 0.66,
    "+Z": 0.88,
    "-Z": 0.60,
}


def _corner_arrays(ax, ay, az):
    """(n,4,3) の空配列を作る"""
    n = len(ax)
    return np.empty((n, 4, 3), dtype=np.float32)


def build_mesh(ids, origin, step=1, include_clouds=False):
    """ids: uint16 [Y,Z,X] の領域配列。origin=(x0,y0,z0)。
    戻り値: positions (N,3) float32, colors (N,4) uint8, indices (M,) uint32
    """
    x0, y0, z0 = origin
    if step > 1:
        ids = ids[::step, ::step, ::step]
    solid = ids != 0
    if not include_clouds:
        solid &= (ids != CLOUD_ID)
    if not solid.any():
        return (np.zeros((0, 3), np.float32),
                np.zeros((0, 4), np.uint8),
                np.zeros((0,), np.uint32))

    p = np.zeros((solid.shape[0] + 2, solid.shape[1] + 2, solid.shape[2] + 2), np.bool_)
    p[1:-1, 1:-1, 1:-1] = solid
    c = p[1:-1, 1:-1, 1:-1]
    neighbors = {
        "+X": p[1:-1, 1:-1, 2:],
        "-X": p[1:-1, 1:-1, :-2],
        "+Y": p[2:, 1:-1, 1:-1],
        "-Y": p[:-2, 1:-1, 1:-1],
        "+Z": p[1:-1, 2:, 1:-1],
        "-Z": p[1:-1, :-2, 1:-1],
    }

    lut = build_color_lut()
    S = float(step)

    pos_list, col_list, idx_list = [], [], []
    vbase = 0

    for d, nb in neighbors.items():
        mask = c & ~nb
        if not mask.any():
            continue
        coords = np.argwhere(mask)          # (y,z,x)
        n = coords.shape[0]
        X = (coords[:, 2] * step + x0).astype(np.float32)
        Y = (coords[:, 0] * step + y0).astype(np.float32)
        Z = (coords[:, 1] * step + z0).astype(np.float32)

        P = _corner_arrays(X, Y, Z)
        if d == "+X":
            P[:, 0] = np.stack([X + S, Y, Z], 1)
            P[:, 1] = np.stack([X + S, Y, Z + S], 1)
            P[:, 2] = np.stack([X + S, Y + S, Z + S], 1)
            P[:, 3] = np.stack([X + S, Y + S, Z], 1)
        elif d == "-X":
            P[:, 0] = np.stack([X, Y, Z], 1)
            P[:, 1] = np.stack([X, Y + S, Z], 1)
            P[:, 2] = np.stack([X, Y + S, Z + S], 1)
            P[:, 3] = np.stack([X, Y, Z + S], 1)
        elif d == "+Y":
            P[:, 0] = np.stack([X, Y + S, Z], 1)
            P[:, 1] = np.stack([X, Y + S, Z + S], 1)
            P[:, 2] = np.stack([X + S, Y + S, Z + S], 1)
            P[:, 3] = np.stack([X + S, Y + S, Z], 1)
        elif d == "-Y":
            P[:, 0] = np.stack([X, Y, Z], 1)
            P[:, 1] = np.stack([X + S, Y, Z], 1)
            P[:, 2] = np.stack([X + S, Y, Z + S], 1)
            P[:, 3] = np.stack([X, Y, Z + S], 1)
        elif d == "+Z":
            P[:, 0] = np.stack([X, Y, Z + S], 1)
            P[:, 1] = np.stack([X + S, Y, Z + S], 1)
            P[:, 2] = np.stack([X + S, Y + S, Z + S], 1)
            P[:, 3] = np.stack([X, Y + S, Z + S], 1)
        else:  # -Z
            P[:, 0] = np.stack([X, Y, Z], 1)
            P[:, 1] = np.stack([X, Y + S, Z], 1)
            P[:, 2] = np.stack([X + S, Y + S, Z], 1)
            P[:, 3] = np.stack([X + S, Y, Z], 1)

        cid = ids[coords[:, 0], coords[:, 1], coords[:, 2]]
        shade = _FACE_SHADE[d]
        # ブロックごとの微妙な色ムラ（単調な面に質感を出す）
        xi = (coords[:, 2] * step + x0).astype(np.uint32)
        yi = (coords[:, 0] * step + y0).astype(np.uint32)
        zi = (coords[:, 1] * step + z0).astype(np.uint32)
        hsh = (xi * np.uint32(73856093)) ^ (yi * np.uint32(19349663)) ^ (zi * np.uint32(83492791))
        jitter = 0.92 + 0.16 * ((hsh & np.uint32(0xFF)).astype(np.float32) / 255.0)
        rgb = np.clip(lut[cid] * (shade * jitter)[:, None] * 255.0, 0, 255).astype(np.uint8)
        C = np.empty((n, 4, 4), dtype=np.uint8)
        C[:, :, :3] = rgb[:, None, :]
        C[:, :, 3] = 255

        pos_list.append(P.reshape(-1, 3))
        col_list.append(C.reshape(-1, 4))

        base = (np.arange(n, dtype=np.uint32) * 4) + vbase
        pat = np.array([0, 1, 2, 0, 2, 3], dtype=np.uint32)
        idx_list.append((base[:, None] + pat[None, :]).reshape(-1))
        vbase += n * 4

    if not pos_list:
        return (np.zeros((0, 3), np.float32),
                np.zeros((0, 4), np.uint8),
                np.zeros((0,), np.uint32))
    return (np.concatenate(pos_list), np.concatenate(col_list),
            np.concatenate(idx_list))


# ---------------------------------------------------------------------------
# 行列（すべて列優先＝OpenGL標準で構築）
# ---------------------------------------------------------------------------
def perspective(fovy, aspect, near, far):
    """OpenGL標準の列優先透視射影行列を返す"""
    f = 1.0 / math.tan(fovy / 2.0)
    m = np.zeros((4, 4), np.float32)
    m[0, 0] = f / aspect
    m[1, 1] = f
    m[2, 2] = (near + far) / (near - far)
    m[2, 3] = (2.0 * near * far) / (near - far)
    m[3, 2] = -1.0
    return m  # 列優先


def look_at(eye, target, up):
    """OpenGL標準の列優先ビュー行列を返す"""
    eye = np.asarray(eye, np.float64)
    target = np.asarray(target, np.float64)
    up = np.asarray(up, np.float64)
    f = target - eye
    f /= np.linalg.norm(f)
    s = np.cross(f, up)
    s /= np.linalg.norm(s)
    u = np.cross(s, f)
    m = np.eye(4, dtype=np.float32)
    # 列優先なので、列にベクトルを入れる
    m[0, 0] = s[0]; m[1, 0] = s[1]; m[2, 0] = s[2]
    m[0, 1] = u[0]; m[1, 1] = u[1]; m[2, 1] = u[2]
    m[0, 2] = -f[0]; m[1, 2] = -f[1]; m[2, 2] = -f[2]
    m[0, 3] = -np.dot(s, eye)
    m[1, 3] = -np.dot(u, eye)
    m[2, 3] = np.dot(f, eye)
    return m  # 列優先


# ---------------------------------------------------------------------------
# OpenGL
# ---------------------------------------------------------------------------
MESH_VS = """#version 330 core
layout(location=0) in vec3 aPos;
layout(location=1) in vec4 aColor;
uniform mat4 uMVP;
uniform mat4 uMV;
out vec4 vColor;
out float vDist;
void main(){
    vec4 vp = uMV * vec4(aPos, 1.0);
    vDist = length(vp.xyz);
    vColor = aColor;
    gl_Position = uMVP * vec4(aPos, 1.0);
}
"""

MESH_FS = """#version 330 core
in vec4 vColor;
in float vDist;
uniform vec3 uFogColor;
uniform float uFogStart;
uniform float uFogEnd;
out vec4 FragColor;
void main(){
    float f = clamp((vDist - uFogStart) / (uFogEnd - uFogStart), 0.0, 1.0);
    vec3 col = mix(vColor.rgb, uFogColor, f);
    FragColor = vec4(col, 1.0);
}
"""

HUD_VS = """#version 330 core
layout(location=0) in vec2 aPos;
layout(location=1) in vec2 aUV;
out vec2 vUV;
void main(){
    vUV = aUV;
    gl_Position = vec4(aPos, 0.0, 1.0);
}
"""

HUD_FS = """#version 330 core
in vec2 vUV;
uniform sampler2D uTex;
out vec4 FragColor;
void main(){
    FragColor = texture(uTex, vUV);
}
"""


class GLRenderer:
    def __init__(self, positions, colors, indices, width, height):
        from OpenGL.GL import (GL_ARRAY_BUFFER, GL_ELEMENT_ARRAY_BUFFER, GL_STATIC_DRAW,
                               GL_FLOAT, GL_FALSE, GL_UNSIGNED_BYTE, GL_TRUE,
                               GL_UNSIGNED_INT, GL_VERTEX_SHADER, GL_FRAGMENT_SHADER,
                               GL_TEXTURE_2D, GL_RGBA, GL_UNSIGNED_BYTE as GL_UBYTE,
                               GL_TEXTURE_MIN_FILTER, GL_TEXTURE_MAG_FILTER, GL_LINEAR,
                               GL_TEXTURE_WRAP_S, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE,
                               GL_TRIANGLES, GL_DEPTH_TEST, GL_BLEND,
                               GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA, GL_TEXTURE0,
                               GL_RGBA8, GL_UNPACK_ALIGNMENT)
        from OpenGL.GL import (glGenVertexArrays, glBindVertexArray, glGenBuffers,
                               glBindBuffer, glBufferData, glEnableVertexAttribArray,
                               glVertexAttribPointer, glDrawElements, glEnable,
                               glDisable, glDepthFunc, glBlendFunc, glActiveTexture,
                               glGenTextures, glBindTexture, glTexParameteri,
                               glTexImage2D, glUniform1i, glPixelStorei, glClearColor,
                               glClear, glViewport, glUseProgram, glUniformMatrix4fv,
                               glUniform3f, glUniform1f, glGetUniformLocation,
                               GL_LEQUAL, GL_COLOR_BUFFER_BIT, GL_DEPTH_BUFFER_BIT)
        from OpenGL.GL import shaders

        self.width = width
        self.height = height
        self.n_indices = int(len(indices))

        self.mesh_prog = shaders.compileProgram(
            shaders.compileShader(MESH_VS, GL_VERTEX_SHADER),
            shaders.compileShader(MESH_FS, GL_FRAGMENT_SHADER),
        )
        self.hud_prog = shaders.compileProgram(
            shaders.compileShader(HUD_VS, GL_VERTEX_SHADER),
            shaders.compileShader(HUD_FS, GL_FRAGMENT_SHADER),
        )

        # --- mesh VAO ---
        self.vao = glGenVertexArrays(1)
        glBindVertexArray(self.vao)
        self.vbo_pos = glGenBuffers(1)
        glBindBuffer(GL_ARRAY_BUFFER, self.vbo_pos)
        glBufferData(GL_ARRAY_BUFFER, positions.nbytes, positions, GL_STATIC_DRAW)
        glEnableVertexAttribArray(0)
        glVertexAttribPointer(0, 3, GL_FLOAT, GL_FALSE, 0, None)

        self.vbo_col = glGenBuffers(1)
        glBindBuffer(GL_ARRAY_BUFFER, self.vbo_col)
        glBufferData(GL_ARRAY_BUFFER, colors.nbytes, colors, GL_STATIC_DRAW)
        glEnableVertexAttribArray(1)
        glVertexAttribPointer(1, 4, GL_UNSIGNED_BYTE, GL_TRUE, 0, None)

        self.ibo = glGenBuffers(1)
        glBindBuffer(GL_ELEMENT_ARRAY_BUFFER, self.ibo)
        glBufferData(GL_ELEMENT_ARRAY_BUFFER, indices.nbytes, indices, GL_STATIC_DRAW)
        glBindVertexArray(0)

        # uniforms
        self.u_mvp = glGetUniformLocation(self.mesh_prog, "uMVP")
        self.u_mv = glGetUniformLocation(self.mesh_prog, "uMV")
        self.u_fogc = glGetUniformLocation(self.mesh_prog, "uFogColor")
        self.u_fogs = glGetUniformLocation(self.mesh_prog, "uFogStart")
        self.u_foge = glGetUniformLocation(self.mesh_prog, "uFogEnd")

        # --- HUD ---
        self.hud_vao = glGenVertexArrays(1)
        glBindVertexArray(self.hud_vao)
        self.hud_vbo = glGenBuffers(1)
        glBindBuffer(GL_ARRAY_BUFFER, self.hud_vbo)
        glBufferData(GL_ARRAY_BUFFER, 6 * 4 * 4, None, GL_STATIC_DRAW)  # 6 verts * (2+2) float
        glEnableVertexAttribArray(0)
        glVertexAttribPointer(0, 2, GL_FLOAT, GL_FALSE, 16, None)
        glEnableVertexAttribArray(1)
        glVertexAttribPointer(1, 2, GL_FLOAT, GL_FALSE, 16, ctypes.c_void_p(8))
        glBindVertexArray(0)

        self.hud_tex = glGenTextures(1)
        glBindTexture(GL_TEXTURE_2D, self.hud_tex)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE)
        glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA8, 1, 1, 0, GL_RGBA, GL_UBYTE,
                     b"\x00\x00\x00\x00")
        self.hud_size = (0, 0)
        self.u_hudtex = glGetUniformLocation(self.hud_prog, "uTex")
        glPixelStorei(GL_UNPACK_ALIGNMENT, 1)

        self.fog_color = (0.55, 0.72, 0.92)

    def set_hud_texture(self, surf):
        from OpenGL.GL import (GL_TEXTURE_2D, GL_RGBA, GL_UNSIGNED_BYTE, GL_RGBA8,
                               glBindTexture, glTexImage2D, glPixelStorei, GL_UNPACK_ALIGNMENT)
        import pygame
        flipped = pygame.transform.flip(surf, False, True)
        data = pygame.image.tostring(flipped, "RGBA", False)
        w, h = surf.get_size()
        glBindTexture(GL_TEXTURE_2D, self.hud_tex)
        glPixelStorei(GL_UNPACK_ALIGNMENT, 1)
        glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA8, w, h, 0, GL_RGBA, GL_UNSIGNED_BYTE, data)
        self.hud_size = (w, h)

    def draw(self, mvp, mv, dist, hud_quad=None):
        from OpenGL.GL import (GL_COLOR_BUFFER_BIT, GL_DEPTH_BUFFER_BIT, GL_DEPTH_TEST,
                               GL_BLEND, GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA, GL_TRIANGLES,
                               GL_TEXTURE0, GL_TEXTURE_2D, GL_LEQUAL, glClearColor,
                               glClear, glEnable, glDisable, glDepthFunc, glBlendFunc,
                               glViewport, glUseProgram, glUniformMatrix4fv,
                               glUniform3f, glUniform1f, glBindVertexArray,
                               glDrawElements, glDrawArrays, GL_UNSIGNED_INT, glActiveTexture,
                               glUniform1i, glBindTexture, glBindBuffer, GL_ARRAY_BUFFER,
                               glBufferSubData, glBufferData, GL_STATIC_DRAW)
        glViewport(0, 0, self.width, self.height)
        glClearColor(self.fog_color[0], self.fog_color[1], self.fog_color[2], 1.0)
        glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT)
        glEnable(GL_DEPTH_TEST)
        glDepthFunc(GL_LEQUAL)

        glUseProgram(self.mesh_prog)
        # numpyは行優先メモリレイアウトなので transpose=True で列優先に転置して渡す
        glUniformMatrix4fv(self.u_mvp, 1, True, np.ascontiguousarray(mvp, dtype=np.float32))
        glUniformMatrix4fv(self.u_mv, 1, True, np.ascontiguousarray(mv, dtype=np.float32))
        glUniform3f(self.u_fogc, *self.fog_color)
        glUniform1f(self.u_fogs, dist * 1.7)
        glUniform1f(self.u_foge, dist * 4.5)
        glBindVertexArray(self.vao)
        glDrawElements(GL_TRIANGLES, self.n_indices, GL_UNSIGNED_INT, None)
        glBindVertexArray(0)

        if hud_quad is not None and self.hud_size[0] > 0:
            x0, y0, x1, y1 = hud_quad
            verts = np.array([
                x0, y0, 0, 0,
                x1, y0, 1, 0,
                x1, y1, 1, 1,
                x0, y0, 0, 0,
                x1, y1, 1, 1,
                x0, y1, 0, 1,
            ], dtype=np.float32)
            glDisable(GL_DEPTH_TEST)
            glEnable(GL_BLEND)
            glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA)
            glUseProgram(self.hud_prog)
            glActiveTexture(GL_TEXTURE0)
            glBindTexture(GL_TEXTURE_2D, self.hud_tex)
            glUniform1i(self.u_hudtex, 0)
            glBindVertexArray(self.hud_vao)
            glBindBuffer(GL_ARRAY_BUFFER, self.hud_vbo)
            glBufferSubData(GL_ARRAY_BUFFER, 0, verts.nbytes, verts)
            glDrawArrays(GL_TRIANGLES, 0, 6)
            glBindVertexArray(0)
            glDisable(GL_BLEND)


# ---------------------------------------------------------------------------
# HUD
# ---------------------------------------------------------------------------
def make_hud_surface(lines, font):
    import pygame
    pad = 10
    rendered = [font.render(s, True, (245, 245, 245)) for s in lines]
    w = max(r.get_width() for r in rendered) + pad * 2
    h = sum(r.get_height() for r in rendered) + pad * 2
    surf = pygame.Surface((w, h), pygame.SRCALPHA)
    surf.fill((10, 14, 20, 150))
    y = pad
    for r in rendered:
        surf.blit(r, (pad, y))
        y += r.get_height()
    return surf


def hud_ndc(mw, mh, W, H, margin=10):
    x0 = -1.0 + 2.0 * margin / W
    x1 = -1.0 + 2.0 * (margin + mw) / W
    y1 = 1.0 - 2.0 * margin / H
    y0 = 1.0 - 2.0 * (margin + mh) / H
    return (x0, y0, x1, y1)


# ---------------------------------------------------------------------------
# メイン
# ---------------------------------------------------------------------------
def _auto_center(ids, radius):
    """地形の変化（高さの標準偏差）が大きく、未生成の平坦な石を避ける中心を選ぶ"""
    solid = (ids != 0) & (ids != CLOUD_ID)
    any_s = solid.any(axis=0)
    top = (WORLD_Y - 1 - np.argmax(solid[::-1], axis=0)).astype(np.float64)
    top = np.where(any_s, top, 0.0)
    H, W = top.shape
    r = min(radius, H // 2 - 1, W // 2 - 1)
    if r < 8:
        return W // 2, H // 2
    I = np.zeros((H + 1, W + 1))
    I2 = np.zeros((H + 1, W + 1))
    I[1:, 1:] = top.cumsum(0).cumsum(1)
    I2[1:, 1:] = (top * top).cumsum(0).cumsum(1)

    def wsum(A, y0, y1, x0, x1):
        return A[y1, x1] - A[y0, x1] - A[y1, x0] + A[y0, x0]

    step = max(16, r // 4)
    best_score, best = -1.0, (W // 2, H // 2)
    for cz in range(r, H - r + 1, step):
        for cx in range(r, W - r + 1, step):
            y0, y1, x0, x1 = cz - r, cz + r, cx - r, cx + r
            n = (y1 - y0) * (x1 - x0)
            s = wsum(I, y0, y1, x0, x1)
            s2 = wsum(I2, y0, y1, x0, x1)
            mean = s / n
            std = max(0.0, s2 / n - mean * mean) ** 0.5
            frac191 = float((top[y0:y1, x0:x1] >= 190).mean())
            score = std * (1.0 - 0.7 * frac191)
            if score > best_score:
                best_score, best = score, (cx, cz)
    return best


def load_ids(path, center, radius, full):
    w = World.load(path)
    if full:
        x0, x1, z0, z1 = 0, WORLD_X, 0, WORLD_Z
        ids = None
    elif center is not None:
        cx, cz = center
        x0 = max(0, cx - radius); x1 = min(WORLD_X, cx + radius)
        z0 = max(0, cz - radius); z1 = min(WORLD_Z, cz + radius)
        ids = None
    else:
        ids = w.as_world()
        center = _auto_center(ids, radius)
        print(f"  自動中心: x={center[0]} z={center[1]}")
        cx, cz = center
        x0 = max(0, cx - radius); x1 = min(WORLD_X, cx + radius)
        z0 = max(0, cz - radius); z1 = min(WORLD_Z, cz + radius)
    sub = np.ascontiguousarray(ids[0:WORLD_Y, z0:z1, x0:x1]) if ids is not None else w.region(x0, x1, z0, z1)
    # 目標高さ（地表の中央値）
    solid = sub != 0
    any_s = solid.any(axis=0)
    top = sub.shape[0] - 1 - np.argmax(solid[::-1], axis=0)
    top = np.where(any_s, top, 0)
    if full:
        target_y = WORLD_Y * 0.5
    else:
        target_y = float(np.median(top[any_s])) if any_s.any() else 80.0
    del w
    return sub, (x0, 0, z0), (x0, x1, z0, z1), target_y


def main():
    ap = argparse.ArgumentParser(description="Cube Creator X 3D viewer")
    ap.add_argument("sav")
    ap.add_argument("--center", nargs=2, type=int, default=None, metavar=("X", "Z"),
                    help="表示中心（既定は地形の変化が大きい場所を自動選択）")
    ap.add_argument("--radius", type=int, default=128)
    ap.add_argument("--full", action="store_true")
    ap.add_argument("--step", type=int, default=1)
    ap.add_argument("--clouds", action="store_true")
    ap.add_argument("--size", default="1280x800")
    ap.add_argument("--yaw", type=float, default=0.7)
    ap.add_argument("--pitch", type=float, default=0.55)
    ap.add_argument("--dist", type=float, default=0.0)
    ap.add_argument("--target-y", type=float, default=None,
                    help="カメラの注視点の高さ（既定は地表の中央値）")
    ap.add_argument("--shot", default=None)
    args = ap.parse_args()

    W, H = (int(v) for v in args.size.lower().split("x"))

    print("読み込み中:", args.sav)
    t0 = time.time()
    ids, origin, bounds, target_y = load_ids(args.sav, args.center, args.radius, args.full)
    if args.target_y is not None:
        target_y = float(args.target_y)
    x0, x1, z0, z1 = bounds
    print(f"  領域: x {x0}..{x1}  z {z0}..{z1}  y 0..{WORLD_Y}  "
          f"({ids.shape[2]}x{ids.shape[0]}x{ids.shape[1]})  {time.time()-t0:.1f}s")

    t0 = time.time()
    pos, col, idx = build_mesh(ids, origin, step=max(1, args.step),
                               include_clouds=args.clouds)
    nfaces = len(idx) // 6
    print(f"  メッシュ: 面 {nfaces:,d} / 頂点 {len(pos):,d} / "
          f"{pos.nbytes/1e6+col.nbytes/1e6+idx.nbytes/1e6:.1f}MB  {time.time()-t0:.1f}s")
    del ids

    import pygame
    pygame.init()
    pygame.display.gl_set_attribute(pygame.GL_CONTEXT_MAJOR_VERSION, 3)
    pygame.display.gl_set_attribute(pygame.GL_CONTEXT_MINOR_VERSION, 3)
    pygame.display.gl_set_attribute(pygame.GL_CONTEXT_PROFILE_MASK,
                                    pygame.GL_CONTEXT_PROFILE_CORE)
    flags = pygame.DOUBLEBUF | pygame.OPENGL | pygame.RESIZABLE
    screen = pygame.display.set_mode((W, H), flags)
    pygame.display.set_caption("Cube Creator X 3D Viewer")

    renderer = GLRenderer(pos, col, idx, W, H)
    del pos, col, idx

    # フォント
    try:
        fp = pygame.font.match_font("dejavusansmono")
        font = pygame.font.Font(fp, 15)
    except Exception:
        font = pygame.font.Font(None, 18)

    # カメラ
    target = np.array([(x0 + x1) * 0.5, target_y, (z0 + z1) * 0.5], dtype=np.float64)
    span = max(x1 - x0, z1 - z0)
    if args.dist > 0:
        default_dist = args.dist
    elif args.full:
        default_dist = span * 2.0 + 80.0
    else:
        default_dist = span * 1.6 + 60.0
    cam = {
        "target": target.copy(),
        "yaw": args.yaw,
        "pitch": args.pitch,
        "dist": default_dist,
    }

    def cam_eye():
        cp = math.cos(cam["pitch"])
        d = np.array([cp * math.sin(cam["yaw"]),
                      math.sin(cam["pitch"]),
                      cp * math.cos(cam["yaw"])])
        return cam["target"] + cam["dist"] * d

    def reset_cam():
        cam["target"] = target.copy()
        cam["yaw"] = args.yaw
        cam["pitch"] = args.pitch
        cam["dist"] = default_dist

    def render_frame():
        eye = cam_eye()
        view = look_at(eye, cam["target"], (0, 1, 0))   # 列優先
        proj = perspective(math.radians(45.0), W / max(1, H), 0.5, 5000.0)  # 列優先
        mvp = proj @ view  # 列優先では P * V
        return eye, view, mvp

    hud_surf = None
    hud_last = 0.0
    fps = 0.0

    clock = pygame.time.Clock()
    dragging = 0
    last_mouse = (0, 0)

    running = True
    frames = 0
    t_start = time.time()

    while running:
        dt = clock.tick(60) / 1000.0
        frames += 1

        for ev in pygame.event.get():
            if ev.type == pygame.QUIT:
                running = False
            elif ev.type == pygame.KEYDOWN:
                if ev.key == pygame.K_ESCAPE:
                    running = False
                elif ev.key == pygame.K_r:
                    reset_cam()
                elif ev.key == pygame.K_1:
                    cam["yaw"], cam["pitch"] = 0.7, 0.55
                elif ev.key == pygame.K_2:
                    cam["yaw"], cam["pitch"] = 0.0, 1.35
                elif ev.key == pygame.K_3:
                    cam["yaw"], cam["pitch"] = 1.57, 0.15
                elif ev.key == pygame.K_4:
                    cam["yaw"], cam["pitch"] = -1.57, 0.15
            elif ev.type == pygame.MOUSEBUTTONDOWN:
                if ev.button in (1, 2, 3):
                    dragging = ev.button
                    last_mouse = ev.pos
                elif ev.button == 4:
                    cam["dist"] = max(4.0, cam["dist"] * 0.9)
                elif ev.button == 5:
                    cam["dist"] = min(4000.0, cam["dist"] * 1.1)
            elif ev.type == pygame.MOUSEBUTTONUP:
                dragging = 0
            elif ev.type == pygame.MOUSEWHEEL:
                cam["dist"] = max(4.0, min(4000.0, cam["dist"] * (0.9 ** ev.y)))
            elif ev.type == pygame.MOUSEMOTION:
                if dragging:
                    dx = ev.pos[0] - last_mouse[0]
                    dy = ev.pos[1] - last_mouse[1]
                    last_mouse = ev.pos
                    if dragging == 1:
                        cam["yaw"] -= dx * 0.008
                        cam["pitch"] = max(-1.45, min(1.45, cam["pitch"] + dy * 0.008))
                    else:
                        yaw = cam["yaw"]
                        right = np.array([math.cos(yaw), 0.0, -math.sin(yaw)])
                        up = np.array([0.0, 1.0, 0.0])
                        s = cam["dist"] * 0.0016
                        cam["target"] -= right * dx * s
                        cam["target"] += up * dy * s
            elif ev.type == pygame.VIDEORESIZE:
                W, H = ev.w, ev.h
                renderer.width, renderer.height = W, H

        # キー移動
        keys = pygame.key.get_pressed()
        yaw = cam["yaw"]
        fwd = np.array([-math.sin(yaw), 0.0, -math.cos(yaw)])
        right = np.array([math.cos(yaw), 0.0, -math.sin(yaw)])
        spd = max(8.0, cam["dist"] * 0.9) * dt
        if keys[pygame.K_w]:
            cam["target"] += fwd * spd
        if keys[pygame.K_s]:
            cam["target"] -= fwd * spd
        if keys[pygame.K_d]:
            cam["target"] += right * spd
        if keys[pygame.K_a]:
            cam["target"] -= right * spd
        if keys[pygame.K_e]:
            cam["target"][1] += spd
        if keys[pygame.K_q]:
            cam["target"][1] -= spd

        eye, view, mvp = render_frame()

        now = time.time()
        if now - hud_last > 0.2:
            hud_last = now
            fps = frames / max(1e-6, now - t_start)
            lines = [
                "Cube Creator X - 3D Viewer",
                f"faces {nfaces:,d}   region x{x0}-{x1} z{z0}-{z1}   {fps:4.0f} fps",
                "LMB drag: orbit   wheel: zoom   RMB drag: pan",
                "WASD: move   Q/E: down/up   R: reset   1-4: views   Esc: quit",
            ]
            hud_surf = make_hud_surface(lines, font)
            renderer.set_hud_texture(hud_surf)

        if hud_surf is not None:
            quad = hud_ndc(hud_surf.get_width(), hud_surf.get_height(), W, H)
        else:
            quad = None
        renderer.draw(mvp, view, cam["dist"], quad)

        if args.shot:
            from OpenGL.GL import glReadPixels, GL_RGBA, GL_UNSIGNED_BYTE, glPixelStorei, GL_PACK_ALIGNMENT
            glPixelStorei(GL_PACK_ALIGNMENT, 1)
            data = glReadPixels(0, 0, W, H, GL_RGBA, GL_UNSIGNED_BYTE)
            arr = np.frombuffer(data, dtype=np.uint8).reshape(H, W, 4)[::-1]  # top-down
            rgb = np.ascontiguousarray(arr[:, :, :3])                          # (H,W,3)
            surf = pygame.image.frombuffer(rgb.tobytes(), (W, H), "RGB")
            pygame.image.save(surf, args.shot)
            print("スクリーンショット保存:", args.shot)
            running = False
        else:
            pygame.display.flip()

    pygame.quit()
    print("終了")


if __name__ == "__main__":
    main()
