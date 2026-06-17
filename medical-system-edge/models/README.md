This directory is reserved for second-stage ECG classification models.

Suggested future artifacts:
- `ecg_arrhythmia.onnx`
- `ecg_arrhythmia.tflite`

Current status:
- The project uses the built-in placeholder inferer in `ecg_model_infer.py`.
- When a real model is ready, keep the public inference interface unchanged and
  switch the backend implementation internally.
