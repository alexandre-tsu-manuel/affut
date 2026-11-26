"""crop.py <in.png> <out-prefix> <slice_height>: cuts a tall screenshot into slices for review."""
import sys
from PIL import Image
im = Image.open(sys.argv[1]); h = int(sys.argv[3])
for i, y in enumerate(range(0, im.height, h)):
    im.crop((0, y, im.width, min(im.height, y + h))).save(f"{sys.argv[2]}-{i}.png")
print(im.size, (im.height + h - 1) // h, "slices")
