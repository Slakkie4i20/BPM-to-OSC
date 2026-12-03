"""Turns the app icon artwork into a 1024x1024 macOS icon PNG (used by make_icon.sh).

The source is a rounded square with a thin light rim on a plain black background.
This finds the rim's outer edge and corner radii, cuts the shape out just inside
the rim (so the antialiased edge is rim colour, never black), and places it on a
transparent 1024 canvas at Apple's icon size (824 px, ~80%) with the standard soft
drop shadow. Uses CoreGraphics through pyobjc (already a dependency on macOS).

With --layer it writes the full-bleed layer for the Icon Composer icon (AppIcon.icon)
instead: the artwork inside the rim, scaled to fill the square (proportions kept, a
little cropped at the sides). macOS draws its own rounded shape, edge and shadow over it.

    .venv/bin/python tools/prep_icon.py assets/icon-source.png assets/BPMSync-1024.png
    .venv/bin/python tools/prep_icon.py --layer assets/icon-source.png assets/AppIcon.icon/Assets/art.png
"""
import sys

import numpy as np
import Quartz
from Foundation import NSURL

CANVAS = 1024
ART = 824            # Apple macOS icon grid: 824 px artwork on a 1024 canvas
SHADOW_BLUR = 28     # Apple template shadow: 28 px blur, 12 px down, 50 % black
SHADOW_OFFSET = 12
SHADOW_ALPHA = 0.5
RIM_THRESHOLD = 45   # luminance: rim pixels are 70-240, the glow outside stays below ~35
INSET = 1.0          # px inside the rim's outer edge, keeps black / glow out of edge pixels
LAYER_INSET = 8.0    # px inside the rim's outer edge for the full-bleed layer: no rim, the system draws an edge


def load(path):
    source = Quartz.CGImageSourceCreateWithURL(NSURL.fileURLWithPath_(path), None)
    if source is None:
        sys.exit(f"cannot read {path}")
    image = Quartz.CGImageSourceCreateImageAtIndex(source, 0, None)
    w, h = Quartz.CGImageGetWidth(image), Quartz.CGImageGetHeight(image)
    ctx = bitmap(w, h)
    Quartz.CGContextDrawImage(ctx, Quartz.CGRectMake(0, 0, w, h), image)
    data = Quartz.CGBitmapContextGetData(ctx).as_buffer(w * h * 4)
    pixels = np.frombuffer(data, dtype=np.uint8).reshape(h, w, 4).copy()  # row 0 = top
    return image, pixels


def bitmap(w, h):
    colour_space = Quartz.CGColorSpaceCreateWithName(Quartz.kCGColorSpaceSRGB)
    return Quartz.CGBitmapContextCreate(None, w, h, 8, w * 4, colour_space,
                                        Quartz.kCGImageAlphaPremultipliedLast)


def find_shape(pixels):
    """Outer edge of the rim: left, top, right, bottom (pixel edges) and top / bottom corner radius"""
    lum = pixels[..., :3].astype(float) @ [0.299, 0.587, 0.114]
    rim = lum > RIM_THRESHOLD
    h, w = rim.shape

    def first(line):
        i = int(np.argmax(line))
        return i if line[i] else None

    rows = range(int(h * 0.35), int(h * 0.65))  # straight parts of the sides
    cols = range(int(w * 0.4), int(w * 0.6))
    left = np.median([first(rim[y]) for y in rows])
    right = np.median([w - 1 - first(rim[y][::-1]) for y in rows]) + 1
    top = np.median([first(rim[:, x]) for x in cols])
    bottom = np.median([h - 1 - first(rim[:, x][::-1]) for x in cols]) + 1

    def radius(ys, edge_y):
        """least squares fit of a circular corner to the rim's left edge in these rows"""
        pts = [(first(rim[y]), y) for y in ys]
        u = np.array([x - left for x, y in pts if x is not None], float)
        v = np.array([abs(y + 0.5 - edge_y) for x, y in pts if x is not None], float)
        best = None
        for r in np.arange(40, min(right - left, bottom - top) / 2, 0.5):
            m = v < r
            pred = r - np.sqrt(np.maximum(r ** 2 - (r - v[m]) ** 2, 0))
            err = np.sqrt(np.mean((u[m] - pred) ** 2))
            if best is None or err < best[1]:
                best = (r, err)
        return best

    span = int((bottom - top) * 0.3)
    r_top, err_top = radius(range(int(top), int(top) + span), top)
    r_bottom, err_bottom = radius(range(int(bottom) - span, int(bottom)), bottom)
    print(f"rim outer edge: x {left:.0f}-{right:.0f}, y {top:.0f}-{bottom:.0f} "
          f"({right - left:.0f} x {bottom - top:.0f} px), corner radius top {r_top} (rms {err_top:.2f} px), "
          f"bottom {r_bottom} (rms {err_bottom:.2f} px)")
    return left, top, right, bottom, r_top, r_bottom


def rounded_rect(x0, y0, x1, y1, r_top, r_bottom):
    """Path in CoreGraphics coordinates (y up): y0 is the bottom edge here"""
    path = Quartz.CGPathCreateMutable()
    Quartz.CGPathMoveToPoint(path, None, x0 + r_bottom, y0)
    Quartz.CGPathAddArcToPoint(path, None, x1, y0, x1, y0 + r_bottom, r_bottom)
    Quartz.CGPathAddArcToPoint(path, None, x1, y1, x1 - r_top, y1, r_top)
    Quartz.CGPathAddArcToPoint(path, None, x0, y1, x0, y1 - r_top, r_top)
    Quartz.CGPathAddArcToPoint(path, None, x0, y0, x0 + r_bottom, y0, r_bottom)
    Quartz.CGPathCloseSubpath(path)
    return path


def main(src, out):
    image, pixels = load(src)
    h, w = pixels.shape[:2]
    left, top, right, bottom, r_top, r_bottom = find_shape(pixels)

    # cut just inside the rim
    left, top, right, bottom = left + INSET, top + INSET, right - INSET, bottom - INSET
    r_top, r_bottom = r_top - INSET, r_bottom - INSET

    # scale the shape to ART px on its longer side (aspect kept), centred on the canvas
    scale = ART / max(right - left, bottom - top)
    art_w, art_h = (right - left) * scale, (bottom - top) * scale
    x0, y0 = (CANVAS - art_w) / 2, (CANVAS - art_h) / 2  # y0: bottom edge (y up)

    ctx = bitmap(CANVAS, CANVAS)
    Quartz.CGContextSetInterpolationQuality(ctx, Quartz.kCGInterpolationHigh)
    Quartz.CGContextSetShouldAntialias(ctx, True)
    shadow = Quartz.CGColorCreateSRGB(0, 0, 0, SHADOW_ALPHA)
    Quartz.CGContextSetShadowWithColor(ctx, Quartz.CGSizeMake(0, -SHADOW_OFFSET), SHADOW_BLUR, shadow)

    # the shadow follows the clipped artwork as a whole
    Quartz.CGContextBeginTransparencyLayer(ctx, None)
    Quartz.CGContextAddPath(ctx, rounded_rect(x0, y0, x0 + art_w, y0 + art_h, r_top * scale, r_bottom * scale))
    Quartz.CGContextClip(ctx)
    # place the whole source so that the shape lands on the clip (source rows count from the top)
    Quartz.CGContextDrawImage(ctx, Quartz.CGRectMake(x0 - left * scale, y0 - (h - bottom) * scale,
                                                     w * scale, h * scale), image)
    Quartz.CGContextEndTransparencyLayer(ctx)

    save_png(ctx, out)
    print(f"wrote {out}: {CANVAS}x{CANVAS}, artwork {art_w:.0f} x {art_h:.0f} px")


def layer(src, out):
    """Full-bleed square layer for Icon Composer: the artwork inside the rim covering the canvas.
    Outside the artwork's own rounded corners it's filled with the body colour, so the system's
    corner mask never shows the rim or the black background.
    """
    image, pixels = load(src)
    h, w = pixels.shape[:2]
    left, top, right, bottom, r_top, r_bottom = find_shape(pixels)
    left, top, right, bottom = left + LAYER_INSET, top + LAYER_INSET, right - LAYER_INSET, bottom - LAYER_INSET
    r_top, r_bottom = r_top - LAYER_INSET, r_bottom - LAYER_INSET

    # body colour: just inside the rim, along the straight parts of the left and right side
    rows = slice(int(h * 0.35), int(h * 0.65))
    side = np.concatenate([pixels[rows, int(left) + 4:int(left) + 12, :3].reshape(-1, 3),
                           pixels[rows, int(right) - 12:int(right) - 4, :3].reshape(-1, 3)])
    body = np.median(side, axis=0) / 255

    # cover the square, centred (the longer side is cropped evenly)
    scale = CANVAS / min(right - left, bottom - top)
    art_w, art_h = (right - left) * scale, (bottom - top) * scale
    x0, y0 = (CANVAS - art_w) / 2, (CANVAS - art_h) / 2

    ctx = bitmap(CANVAS, CANVAS)
    Quartz.CGContextSetInterpolationQuality(ctx, Quartz.kCGInterpolationHigh)
    Quartz.CGContextSetRGBFillColor(ctx, body[0], body[1], body[2], 1.0)
    Quartz.CGContextFillRect(ctx, Quartz.CGRectMake(0, 0, CANVAS, CANVAS))
    Quartz.CGContextAddPath(ctx, rounded_rect(x0, y0, x0 + art_w, y0 + art_h, r_top * scale, r_bottom * scale))
    Quartz.CGContextClip(ctx)
    Quartz.CGContextDrawImage(ctx, Quartz.CGRectMake(x0 - left * scale, y0 - (h - bottom) * scale,
                                                     w * scale, h * scale), image)
    save_png(ctx, out)
    print(f"wrote {out}: {CANVAS}x{CANVAS} full-bleed layer, artwork {art_w:.0f} x {art_h:.0f} px "
          f"(cropped {max(art_w - CANVAS, 0) / 2:.0f} px each side), body colour {np.round(body * 255).astype(int).tolist()}")


def save_png(ctx, out):
    result = Quartz.CGBitmapContextCreateImage(ctx)
    dest = Quartz.CGImageDestinationCreateWithURL(NSURL.fileURLWithPath_(out), "public.png", 1, None)
    Quartz.CGImageDestinationAddImage(dest, result, None)
    if not Quartz.CGImageDestinationFinalize(dest):
        sys.exit(f"cannot write {out}")


if __name__ == "__main__":
    args = sys.argv[1:]
    if len(args) == 3 and args[0] == "--layer":
        layer(args[1], args[2])
    elif len(args) == 2:
        main(args[0], args[1])
    else:
        sys.exit(__doc__)
