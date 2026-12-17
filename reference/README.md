# VTracer Reference

`vtracer` (`vtracer==1.0.0`) is a compiled Rust extension (`vtracer.abi3.so`), so the installed Python wheel contains only the typed Python API stub rather than pure-Python source code.

- **API Stub:** [vtracer_api.pyi](vtracer_api.pyi) (copied from `.venv/lib/python3.12/site-packages/vtracer/__init__.pyi`)
- **Upstream Rust Source:** https://github.com/visioncortex/vtracer
- **App Usage:** See `fast_vectorize()` and `VECTORIZER_PRESETS` in `../converter.py`.
