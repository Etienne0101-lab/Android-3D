# Security

- No API key is in this repo. The backend reads `DEEPSEEK_API_KEY` (or `DEEPSEEK` alias) and `NVIDIA_API_KEY` (or `NVIDIANIM` alias) from the environment only.
- GitHub Actions: `DEEPSEEK_API_KEY: ${{ secrets.deepseek }}` (secret titled "deepseek") and `NVIDIA_API_KEY: ${{ secrets.NVIDIANIM }}`. Never echo either, never log either, never commit `.env`.
- The Android app never holds a key and never calls `api.deepseek.com` or `integrate.api.nvidia.com` directly.
- Tests use fake keys (`sk-test-not-real`, `nvapi-test-not-real`) with mocked HTTP, and assert the key never appears in output.
- Uploads are capped at 200 MB and type-checked (OBJ/FBX/GLB/STL/PLY/USD).
- Rotate a key at build.nvidia.com if it is ever exposed.
