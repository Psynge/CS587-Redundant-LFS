#!/bin/bash
set -e

# Get the testing submodule. Not `update -r`, which git reads as `--rebase`
# and which rewrites your own submodule branch instead of checking out the
# commit this repository pins.
git submodule update --init --recursive

# Use pip to install pytest-cmake, in a virtual environment because the
# distributions this runs on refuse to install into the system python
python3 -m venv .venv
.venv/bin/pip install -U pytest pytest-cmake

# Build everything. find_package(Pytest) looks for share/Pytest/cmake under a
# prefix, and the virtual environment is the prefix that now has it.
cmake -B build -DCMAKE_PREFIX_PATH="$PWD/.venv"
cmake --build build
