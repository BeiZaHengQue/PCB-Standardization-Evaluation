import sys
sys.path.insert(0, r"D:\pcb\PCB-Standardization-Evaluation")
from pathlib import Path
from backend.vision.image_ops import load_bgr_image
from backend.vision.board import extract_board, BoardOptions

d = Path(r"D:\out\新建文件夹 (2)")
imgs = [p for p in d.rglob("*") if p.suffix.lower() in {".jpg",".jpeg",".png",".bmp"}]
print("found", len(imgs))
for p in imgs[:5]:
    img = load_bgr_image(p)
    if img is None:
        print(p.name, "unreadable"); continue
    r = extract_board(img, BoardOptions())
    if r.image is None:
        print(p.name, "no rectified image"); continue
    im = r.image
    print(p.name, im.shape, "corners BGR:", im[0,0].tolist(), im[0,-1].tolist(), im[-1,0].tolist(), im[-1,-1].tolist())
print("default background_color:", BoardOptions().background_color)
