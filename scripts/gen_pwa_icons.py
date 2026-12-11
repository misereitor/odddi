#!/usr/bin/env python3
"""Gera os icones PNG do PWA (stdlib puro: zlib + struct, sem Pillow).

Identidade: fundo azul-marinho #1f3a5f (mesmo do cabecalho em style.css)
com a letra "M" branca (Mia) desenhada por segmentos grossos.
Saida (app/static/icons/):
  icon-192.png          192x192  (cantos arredondados, transparente fora)
  icon-512.png          512x512  (idem)
  icon-maskable-512.png 512x512  (full-bleed, zona segura p/ mascara)
  apple-touch-icon.png  180x180  (full-bleed, como o iOS espera)
Reproduzir: python3 scripts/gen_pwa_icons.py
"""
import struct, zlib
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "app" / "static" / "icons"
BG = (0x1F, 0x3A, 0x5F)      # #1f3a5f cabecalho (style.css)
FG = (0xFF, 0xFF, 0xFF)
TRANSPARENT = (0, 0, 0, 0)


def seg_dist2(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    tam = dx * dx + dy * dy
    t = 0.0 if tam == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / tam))
    cx, cy = ax + t * dx, ay + t * dy
    return (px - cx) ** 2 + (py - cy) ** 2


def render(size, full_bleed=False):
    """RGBA rows: fundo (arredondado ou full-bleed) + 'M' branco."""
    raio = 0.0 if full_bleed else size * 0.20
    # 'M' nos limites fracionarios; maskable usa zona segura menor.
    if full_bleed:
        x0, x1, y0, y1 = 0.30, 0.70, 0.36, 0.64
    else:
        x0, x1, y0, y1 = 0.24, 0.76, 0.30, 0.70
    gros = size * 0.085
    xm, ym = (x0 + x1) / 2, y0 + (y1 - y0) * 0.45
    pontos = [(x0 * size, y1 * size), (x0 * size, y0 * size),
              (xm * size, ym * size), (x1 * size, y0 * size), (x1 * size, y1 * size)]
    segs = list(zip(pontos, pontos[1:]))
    xmin = int(x0 * size - gros); xmax = int(x1 * size + gros)
    ymin = int(y0 * size - gros); ymax = int(y1 * size + gros)
    linhas = []
    for y in range(size):
        linha = bytearray()
        centro_y = max(raio, min(size - 1 - raio, y)) if raio else y
        for x in range(size):
            centro_x = max(raio, min(size - 1 - raio, x)) if raio else x
            dentro = (raio == 0 or (x - centro_x) ** 2 + (y - centro_y) ** 2 <= raio ** 2)
            if not dentro:
                linha += bytes(TRANSPARENT)
                continue
            eh_fg = False
            if ymin <= y <= ymax and xmin <= x <= xmax:
                eh_fg = any(seg_dist2(x, y, ax, ay, bx, by) <= (gros / 2) ** 2
                            for (ax, ay), (bx, by) in segs)
            linha += bytes((*(FG if eh_fg else BG), 255))
        linhas.append(b"\x00" + bytes(linha))
    return b"".join(linhas)


def png(size, raw):
    def chunk(tipo, dados):
        c = struct.pack(">I", len(dados)) + tipo + dados
        return c + struct.pack(">I", zlib.crc32(tipo + dados) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)  # RGBA 8bit
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for nome, tam, bleed in [("icon-192.png", 192, False), ("icon-512.png", 512, False),
                             ("icon-maskable-512.png", 512, True), ("apple-touch-icon.png", 180, True)]:
        (OUT / nome).write_bytes(png(tam, render(tam, bleed)))
        print(f"gerado {OUT / nome} ({tam}x{tam})")


if __name__ == "__main__":
    main()
