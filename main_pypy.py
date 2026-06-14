"""PyPy 专用入口：用 image.frombytes 高速渲染（5000+ FPS 渲染速度）"""
import sys
import os

def _fix_argv():
    fixed = []
    for a in sys.argv:
        try:
            fixed.append(a.encode('utf-8', 'surrogateescape').decode('gbk'))
        except Exception:
            fixed.append(a)
    return fixed

sys.argv = _fix_argv()

import pygame
from cartridge import Cartridge
from bus import Bus
from cpu import CPU
from ppu_fast import PPUFast as PPU
from ppu import PALETTE
from apu import APU

SCALE = 2
WIDTH, HEIGHT = 256 * SCALE, 240 * SCALE

KEY_MAP = {
    pygame.K_z:      0x80,
    pygame.K_x:      0x40,
    pygame.K_RSHIFT: 0x20,
    pygame.K_RETURN: 0x10,
    pygame.K_UP:     0x08,
    pygame.K_DOWN:   0x04,
    pygame.K_LEFT:   0x02,
    pygame.K_RIGHT:  0x01,
}

# 预建 256 entry 的 RGB 查找表 (list of 3-tuples)
PAL_RGB = [PALETTE[i] for i in range(64)]


def build_rgb_bytes(screen_buf):
    """把 PPU 颜色索引缓冲区转成 RGB bytes，供 image.frombytes 使用"""
    pal = PAL_RGB
    out = bytearray(256 * 240 * 3)
    i = 0
    for idx in screen_buf:
        r, g, b = pal[idx]
        out[i]   = r
        out[i+1] = g
        out[i+2] = b
        i += 3
    return bytes(out)


def main():
    if len(sys.argv) < 2:
        print("Usage: pypy3 main_pypy.py <rom.nes>")
        sys.exit(1)

    cart = Cartridge(sys.argv[1])
    ppu  = PPU()
    apu  = APU()
    bus  = Bus()
    cpu  = CPU(bus)
    bus.connect(cart, ppu, apu)
    cpu.reset()

    pygame.init()
    screen = pygame.display.set_mode((WIDTH, HEIGHT))
    pygame.display.set_caption("NES (PyPy) — " + sys.argv[1])
    clock = pygame.time.Clock()

    SKIP = 0
    running = True
    frame   = 0

    while running:
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                running = False
            elif event.type == pygame.KEYDOWN:
                if event.key == pygame.K_r:
                    cpu.reset()
                elif event.key == pygame.K_EQUALS:
                    SKIP = max(0, SKIP - 1)
                elif event.key == pygame.K_MINUS:
                    SKIP = min(9, SKIP + 1)
                elif event.key in KEY_MAP:
                    bus.ctrl[0] |= KEY_MAP[event.key]
            elif event.type == pygame.KEYUP:
                if event.key in KEY_MAP:
                    bus.ctrl[0] &= ~KEY_MAP[event.key] & 0xFF

        # 运行 1+SKIP 帧逻辑，只渲染最后一帧
        for _ in range(1 + SKIP):
            ppu.frame_complete = False
            cycles = 0
            while not ppu.frame_complete:
                ppu.clock()
                cycles += 1
                if cycles % 3 == 0:
                    if ppu.nmi:
                        ppu.nmi = False
                        cpu.nmi()
                    if bus.dma_cycles > 0:
                        bus.dma_cycles -= 1
                    else:
                        cpu.step()
                    apu.clock()

        apu.flush()

        # 高速渲染：image.frombytes 直接从 RGB bytes 建 Surface
        rgb = build_rgb_bytes(ppu.screen)
        surf = pygame.image.frombytes(rgb, (256, 240), 'RGB')
        if SCALE != 1:
            surf = pygame.transform.scale(surf, (WIDTH, HEIGHT))
        screen.blit(surf, (0, 0))

        frame += 1
        if frame % 60 == 0:
            fps = clock.get_fps()
            pygame.display.set_caption(
                "NES (PyPy) — %s  [%.0f FPS  skip=%d  +/-调速]"
                % (sys.argv[1], fps, SKIP)
            )

        pygame.display.flip()
        clock.tick(60)

    pygame.quit()


if __name__ == '__main__':
    main()
