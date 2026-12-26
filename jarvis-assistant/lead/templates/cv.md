## Summary
(4 short lines a person can hear: the task, the data, the model choice, where it runs)

## Goal

## Task type
(detection / segmentation / tracking / classification / OCR / pose; say why)

## Data
- Source and size
- Labels needed and labelling tool (CVAT, Label Studio, Roboflow)
- Train / val / test split and how leakage is avoided
- Augmentations

## Model options
| Option | Why | Trade-off |
|---|---|---|
(at least two, for example YOLO11n vs RT-DETR vs a zero-shot model such as Grounding DINO for prototyping)

## Metrics and targets
- Accuracy: mAP50 and mAP50-95 for detection, IoU for segmentation, IDF1 / HOTA for tracking, CER for OCR
- Speed: latency per frame on the target hardware
- Target numbers to call it done

## Target hardware and deployment
(laptop CPU, edge device, server GPU; export path: ONNX, OpenVINO INT8, TensorRT)

## Pipeline
(capture, preprocess, model, postprocess, tracking, output)

## Tests
- Fixed evaluation set with a scripted metric run
- Latency benchmark on the target hardware
- Regression check: new model must not drop the agreed metric

## Privacy and compliance
(faces or people in frame: consent, retention, where data is stored)

## Out of scope for the first version

## Risks and open questions
