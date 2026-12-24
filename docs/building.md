# Building

You need Python 3.12. Every download has to be built on the system it is made for. The build runs the tests and writes the downloads to `packages/`.

## Windows x64

Install Python 3.12, Git, Inno Setup 6 or 7 and MSYS2. In the MSYS2 UCRT64 terminal:

```sh
pacman -S --needed mingw-w64-ucrt-x86_64-gcc mingw-w64-ucrt-x86_64-cmake mingw-w64-ucrt-x86_64-ninja mingw-w64-ucrt-x86_64-crypto++ mingw-w64-ucrt-x86_64-zlib
```

Then in PowerShell in the source folder:

```powershell
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements-build.txt
$env:PATH = "C:/msys64/ucrt64/bin;" + $env:PATH
.venv/Scripts/python.exe scripts/build.py --iscc "C:/Program Files (x86)/Inno Setup 6/ISCC.exe"
```

## macOS arm64

You need an Apple Silicon Mac with a native arm64 Python.

```sh
brew install cmake cryptopp zlib
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-build.txt
export CMAKE_PREFIX_PATH="$(brew --prefix):$(brew --prefix zlib)"
export MACOSX_DEPLOYMENT_TARGET=15.0
.venv/bin/python scripts/build.py
.venv/bin/python scripts/verify_native_installers.py
```

## Linux x64

Use Ubuntu 22.04 or newer. You need `cmake`, `g++-12`, `libcrypto++-dev`, `zlib1g-dev`, `xvfb` and `dpkg-dev`, plus the Qt and X11 libraries listed in `.github/workflows/build.yml`.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-build.txt
export CXX=g++-12
xvfb-run -a .venv/bin/python scripts/build.py
xvfb-run -a .venv/bin/python scripts/verify_native_installers.py
```

## Development and tests

```sh
python scripts/fetch_backend.py
python -m pytest -q
```

`fetch_backend.py` compiles the extractor into `backend/`. Without it the tests that need the extractor are skipped.

To start the app from source, run `python -m pip install -e .` and then `ps4-pkg-extractor-ui`.

## Command line

```sh
ps4-pkg-extractor-ui --extract example.pkg --output-dir extracted --report result.json
```

This extracts without opening a window. The report file must not exist yet.
