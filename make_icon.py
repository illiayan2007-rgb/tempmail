"""Рисует иконку приложения: ui/icon.ico (16…256) + ui/icon.png (256)."""
import os

from PIL import Image, ImageChops, ImageDraw

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui")
S = 1024  # рисуем крупно и уменьшаем — так 16px остаётся чистым
TOP = (79, 156, 249)
BOTTOM = (32, 78, 160)


def rounded_gradient(size):
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    grad = Image.new("RGBA", (size, size))
    d = ImageDraw.Draw(grad)
    for y in range(size):
        t = y / (size - 1)
        d.line([(0, y), (size, y)], fill=(
            round(TOP[0] + (BOTTOM[0] - TOP[0]) * t),
            round(TOP[1] + (BOTTOM[1] - TOP[1]) * t),
            round(TOP[2] + (BOTTOM[2] - TOP[2]) * t),
            255,
        ))
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, size - 1, size - 1],
                                           radius=int(size * 0.235), fill=255)
    img.paste(grad, (0, 0), mask)
    return img


def draw_icon():
    img = rounded_gradient(S)
    d = ImageDraw.Draw(img)

    # конверт
    w, h = int(S * 0.64), int(S * 0.46)
    x0, y0 = (S - w) // 2, (S - h) // 2
    x1, y1 = x0 + w, y0 + h
    radius = int(S * 0.05)
    d.rounded_rectangle([x0, y0, x1, y1], radius=radius, fill=(255, 255, 255, 255))

    # клапан: залитый треугольник от верхней кромки к середине, обрезанный по скруглению
    mid = (S // 2, y0 + int(h * 0.62))
    card_mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(card_mask).rounded_rectangle([x0, y0, x1, y1], radius=radius, fill=255)
    flap = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(flap).polygon([(x0, y0), (x1, y0), mid], fill=BOTTOM + (255,))
    img.paste(flap, (0, 0), ImageChops.multiply(card_mask, flap.split()[3]))

    # «плечи»: от середины клапана к нижним углам
    lw = int(S * 0.038)
    pad = int(S * 0.06)
    d.line([mid, (x0 + pad, y1 - pad)], fill=(203, 222, 245, 255), width=lw)
    d.line([mid, (x1 - pad, y1 - pad)], fill=(203, 222, 245, 255), width=lw)

    return img


def main():
    big = draw_icon()
    big.resize((256, 256), Image.LANCZOS).save(os.path.join(OUT, "icon.png"))
    big.resize((256, 256), Image.LANCZOS).save(
        os.path.join(OUT, "icon.ico"),
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    print("icon written:", os.path.join(OUT, "icon.ico"))


if __name__ == "__main__":
    main()
