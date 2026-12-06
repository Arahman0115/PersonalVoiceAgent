"""Render the web console's wireframe orb for the floating desktop window."""
import math

from PIL import Image, ImageDraw, ImageFilter

SCALE = 2


class Orb:
    def __init__(self, width):
        self.width = width
        self.pixels = width * SCALE
        self.center = self.pixels / 2
        self.background = self.make_background()
        self.angles = [
            (a, math.sin(a), math.cos(a))
            for a in (step * math.tau / 72 for step in range(73))
        ]
        self.latitudes = [
            (a, math.sin(a), math.cos(a))
            for a in ((line + .7) * math.pi / 28 for line in range(28))
        ]
        self.tilt = math.cos(-.3), math.sin(-.3)

    def ring(self, radius):
        c = self.center
        return c - radius, c - radius, c + radius, c + radius

    def make_background(self):
        backdrop = Image.new("RGBA", (self.pixels, self.pixels), "#c36227")
        glow = Image.radial_gradient("L").resize(backdrop.size).point(
            lambda value: round((1 - value / 255) ** 2.2 * 32)
        )
        backdrop.putalpha(glow)
        c = self.center
        draw = ImageDraw.Draw(backdrop, "RGBA")
        line = (184, 104, 58, 42)
        draw.line((c * .09, c, c * 1.91, c), fill=line)
        draw.line((c, c * .09, c, c * 1.91), fill=line)
        for ratio, alpha in ((.73, 82), (.82, 55), (.91, 46)):
            draw.ellipse(self.ring(c * ratio), outline=(222, 140, 92, alpha), width=SCALE)
        for index in range(100):
            angle = index * math.tau / 100
            outer = c * .895
            inner = outer - c * (.014 if index % 5 else .043)
            x, y = math.cos(angle), math.sin(angle)
            draw.line((c + x * inner, c + y * inner, c + x * outer, c + y * outer),
                      fill=(235, 164, 104, 65 if index % 5 else 137), width=SCALE)
        return backdrop

    def render(self, time, level=0.0, state="idle"):
        c = self.center
        level = min(max(level, 0.0), 1.0)
        active = state == "recording"
        radius = c * (.56 + math.sin(time * 1.55) * .015 + level * .15)
        image = self.background.copy()
        glow = Image.new("L", image.size)
        ImageDraw.Draw(glow).ellipse(
            (c - radius * .78, c - radius * .84, c + radius * .72, c + radius * .71),
            fill=round(56 + level * 89),
        )
        light = Image.new("RGBA", image.size, "#df6a31")
        light.putalpha(glow.filter(ImageFilter.GaussianBlur(radius * .28)))
        image = Image.alpha_composite(image, light)
        draw = ImageDraw.Draw(image, "RGBA")
        for index in range(4):
            angle = index * 90 + time * (9 if active else 5) + 16
            draw.arc(self.ring(c * .82), angle, angle + 22 + level * 24,
                     fill=(255, 120, 88, 225) if active else (227, 163, 115, 170),
                     width=SCALE + int(level * SCALE))
        for index, (latitude, line_radius, vertical) in enumerate(self.latitudes):
            points = []
            cos_tilt, sin_tilt = self.tilt
            for angle, sine, cosine in self.angles:
                warp = math.sin(angle * 3 + latitude * 4 - time) * .07
                warp += math.sin(angle * 5 - latitude * 3 + time * 1.5) * (.034 + level * .10)
                x = cosine * line_radius * (1 + warp)
                z = sine * line_radius
                y = vertical * (1 + warp) + z * .37
                y += math.sin(angle * 2 + latitude * 5 + time * 1.1) * line_radius * .10
                perspective = 1 + z * .17
                x, y = x * radius * perspective, y * radius * perspective * .86
                points.append((c + x * cos_tilt - y * sin_tilt, c + x * sin_tilt + y * cos_tilt))
            highlight = index % 4 == 0
            color = (255, 183, 107, round((150 if highlight else 93) + level * 55))
            draw.line(points, fill=color, width=SCALE if highlight else 1, joint="curve")
        for index in range(36):
            angle = index * 2.399963 + time * (.018 + index % 4 * .006)
            distance = radius * (.48 + ((index * 37) % 107) / 95)
            x, y = c + math.cos(angle) * distance, c + math.sin(angle) * distance * .92
            size = 1.5 if index % 5 == 0 else .8
            alpha = round((.14 + (1 + math.sin(index + time * 1.3)) * .2) * 255)
            draw.ellipse((x - size, y - size, x + size, y + size), fill=(255, 185, 113, alpha))
        return image.resize((self.width, self.width), Image.Resampling.LANCZOS)
