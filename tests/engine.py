#!/usr/bin/env python3
# FT-991A Companion
# Copyright (C) 2026  Charles W. Powell, NK8O
# SPDX-License-Identifier: GPL-3.0-or-later
# (The full GPL notice is in the file LICENSE.)
"""The program's parts under one name, for the tests that need no window."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ft991audio
import ft991cat
import ft991cw
import ft991tci

for _module in (ft991audio, ft991cat, ft991cw, ft991tci):
    globals().update({k: v for k, v in vars(_module).items() if not k.startswith("__")})


def load(name, filename):
    """A program of this repository whose name is not a module's, such as keying-daemon.py."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(name, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), filename))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module
