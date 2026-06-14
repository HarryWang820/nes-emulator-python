import sys
import pygame
import numpy as np
from cartridge import Cartridge
from bus import Bus
from cpu import CPU
from ppu_fast import PPUFast as PPU
from ppu import PALETTE
from apu import APU

SCALE = 2
WIDTH, HEIGHT = 256 * SCALE, 240 * SCALE

KEY_MAP = {
    pygame.K_z:      0x80,  # A
    pygame.K_x:      0x40,  # B
    pygame.K_RSHIFT: 0x20,  # Select
    pygame.K_RETURN: 0x10,  # Start
    pygame.K_UP:     0x08,
    pygame.K_DOWN:   0x04,
    pygame.K_LEFT:   0x02,
    pygame.K_RIGHT:  0x01,
}


def main():
    if len(sys.argv) < 2:
        print("用法: python main.py <rom文件.nes>")
        sys.exit(1)

    cart = Cartridge(sys.argv[1])
    supported = (0, 1, 2, 3, 4, 7, 66, 240)
    if cart.mapper_id not in supported:
        print(f"警告: Mapper {cart.mapper_id} 暂不支持")

    ppu = PPU()
    apu = APU()
    bus = Bus()
    cpu = CPU(bus)
    bus.connect(cart, ppu, apu)
    cpu.reset()

    pygame.init()
    screen = pygame.display.set_mode((WIDTH, HEIGHT))
    pygame.display.set_caption(f"NES — {sys.argv[1]}")
    clock = pygame.time.Clock()
    font = pygame.font.SysFont(None, 24)

    # 预构建调色板 numpy 数组 (64, 3) uint8
    pal_rgb = np.array(PALETTE, dtype=np.uint8)  # shape (64, 3)

    SKIP = 2   # 每渲染1帧，跳过N帧（CPU/PPU仍运行，只省去绘制）

    running = True
    frame = 0
    while running:
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                running = False
            elif event.type == pygame.KEYDOWN:
                if event.key == pygame.K_r:
                    cpu.reset()
                elif event.key == pygame.K_EQUALS:   # + 键减少跳帧
                    SKIP = max(0, SKIP - 1)
                elif event.key == pygame.K_MINUS:    # - 键增加跳帧
                    SKIP = min(9, SKIP + 1)
                elif event.key in KEY_MAP:
                    bus.ctrl[0] |= KEY_MAP[event.key]
            elif event.type == pygame.KEYUP:
                if event.key in KEY_MAP:
                    bus.ctrl[0] &= ~KEY_MAP[event.key] & 0xFF

        # 运行 1+SKIP 帧的逻辑，只绘制最后一帧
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

        # 输出音频
        apu.flush()

        # 快速渲染：用 numpy 把颜色索引批量映射成 RGB
        idx = np.frombuffer(ppu.screen, dtype=np.uint8).reshape((240, 256))
        rgb = pal_rgb[idx]
        surf_arr = np.transpose(rgb, (1, 0, 2))
        surface = pygame.surfarray.make_surface(surf_arr)

        if SCALE != 1:
            surface = pygame.transform.scale(surface, (WIDTH, HEIGHT))
        screen.blit(surface, (0, 0))

        # FPS 显示
        fps = clock.get_fps()
        frame += 1
        if frame % 30 == 0:
            pygame.display.set_caption(f"NES — {sys.argv[1]}  [{fps:.0f} FPS  跳帧x{SKIP}  (+/-调速)]")

        pygame.display.flip()
        clock.tick(60)

    pygame.quit()


if __name__ == '__main__':
    main()
