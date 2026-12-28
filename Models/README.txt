Face model for Unveil's blur check (optional)
=============================================

Put ONE of these OpenCV files in this folder, then restart Unveil and run
"Check for blur" again:

  face_detection_yunet_2023mar.onnx   (preferred - better on side views, small faces)
      https://github.com/opencv/opencv_zoo  -> models/face_detection_yunet/

  haarcascade_frontalface_default.xml (older, frontal faces only)
      https://github.com/opencv/opencv     -> data/haarcascades/

With a face model, Unveil flags photos where the scene is sharp but the
person's face is not ("Focus missed face"). Bursts, spot check and training
work without it. Settings > Blur check shows whether a model was found.


Other files here
================
  sky_yolo26s_ade20k_fp16.onnx   finds the sky (Develop > Masks), see sky_yolo26s_LICENSE.txt
  sky_night_yolo26s_fp16.onnx    the same, for starry skies
  sam2.1_tiny_no_memory.npy      a small part of the object masks, see sam2.1_LICENSE.txt
Don't remove them. The larger smart mask models are downloaded when you first use them.
