import sys
sys.path.insert(0, r"D:\pcb\PCB-Standardization-Evaluation")
import numpy as np
from backend.vision.board import BoardOptions
from tools.rectify_images import letterbox_image, unify_after_correct

bg = BoardOptions().background_color
print("background_color =", bg)

img = np.full((100, 50, 3), (10, 20, 30), dtype=np.uint8)
out = letterbox_image(img, 200, 200, bg)
print("corners:", out[0,0].tolist(), out[0,-1].tolist(), out[-1,0].tolist(), out[-1,-1].tolist())
print("center :", out[100,100].tolist())

out2 = unify_after_correct(img, 200, 200, bg)
print("unify corner:", out2[0,0].tolist(), "ok:", np.array_equal(out2[0,0], np.array(bg, dtype=np.uint8)))
