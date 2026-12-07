"""IT STEP ACADEMY FRONT — запуск: python main.py"""
import os
import sys

import pygame

import audio

from settings import GFX, SCREEN_H, SCREEN_W, TITLE, save_gfx


class App:
    def __init__(self):
        os.environ.setdefault("SDL_WINDOWS_DPI_AWARENESS", "permonitorv2")
        os.environ.setdefault("PYGAME_FORCE_SCALE", "photo")
        os.environ.setdefault("SDL_RENDER_SCALE_QUALITY", "best")
        pygame.mixer.pre_init(44100, -16, 1, 1024)
        pygame.init()
        pygame.display.set_caption(TITLE)
        flags = pygame.SCALED | pygame.RESIZABLE | (pygame.FULLSCREEN if GFX["fullscreen"] else 0)
        self.screen = pygame.display.set_mode((SCREEN_W, SCREEN_H), flags)
        star = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "logo.png")
        try:
            logo = pygame.image.load(star)
            pygame.display.set_icon(logo.subsurface(pygame.Rect(452, 70, 100, 100)))
        except (pygame.error, ValueError, FileNotFoundError):
            pass
        self.clock = pygame.time.Clock()
        self.world = None
        self.renderer = None
        self.running = True
        from screens import LoadingScreen
        self.current = LoadingScreen(self)

    def toggle_fullscreen(self):
        pygame.display.toggle_fullscreen()
        GFX["fullscreen"] = not GFX["fullscreen"]
        save_gfx()

    def restart(self):
        """Новое разрешение применяется только при запуске окна — перезапускаем игру."""
        import subprocess
        subprocess.Popen([sys.executable, os.path.abspath(__file__)], cwd=os.path.dirname(os.path.abspath(__file__)))
        self.quit()

    def go(self, screen):
        self.current = screen

    def quit(self):
        self.running = False

    def run(self):
        while self.running:
            dt = min(0.1, self.clock.tick(GFX["fps"]) / 1000.0)
            for e in pygame.event.get():
                if e.type == pygame.QUIT:
                    self.running = False
                elif e.type == pygame.KEYDOWN and e.key == pygame.K_F11:
                    self.toggle_fullscreen()
                else:
                    self.current.handle(e)
            self.current.update(dt)
            audio.update()
            self.current.draw(self.screen)
            pygame.display.flip()
        pygame.quit()


if __name__ == "__main__":
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    App().run()
