# Third-party notices

PrintPulse is an independent project. The Android client uses the system WebView. The hosted build uses Android’s system certificate authorities. Its launcher icon and interface are original PrintPulse designs.

The Windows archive includes CPython under its Python Software Foundation licence. Its runtime libraries retain their licence files under `runtime/Lib/site-packages`. These include anycubic-lan (MIT, copyright 2026 Nino Bondonno), SQLAlchemy, ONNX Runtime, tokenizers, NumPy, pywin32, cryptography and the OpenAI SDK used for the DeepSeek-compatible client.

The web bundle uses Next.js, React, Apache ECharts, Public Sans and IBM Plex Mono. Their notices are under `licenses/web` in the Windows release. Optional MiniLM model downloads use a pinned revision with SHA-256 verification. See the [model repository](https://huggingface.co/Xenova/all-MiniLM-L6-v2) for its Apache-2.0 licence and model card.

The desktop executable embeds Microsoft WebView2 SDK 1.0.4314.35. Its LICENSE and NOTICE ship inside the executable and are extracted alongside the SDK libraries on first use. The Evergreen WebView2 Runtime is provided separately by Microsoft.

The hosted camera player uses flv.js (Apache-2.0). Its license and frontend dependency notices are included in the Windows bundle. Source: https://github.com/bilibili/flv.js.

Workshop uses Pillow (HPND), python-qrcode (BSD-3-Clause) and the existing NumPy and ONNX Runtime dependencies. OrcaSlicer and the Obico detector weights are separate operator-installed components. [OrcaSlicer](https://github.com/OrcaSlicer/OrcaSlicer) · [Obico model and AGPL-3.0 license](https://github.com/TheSpaghettiDetective/obico-server/tree/master/ml_api)
