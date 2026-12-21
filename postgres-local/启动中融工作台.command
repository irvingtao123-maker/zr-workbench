#!/bin/bash
set -eu
cd "$(dirname "$0")"
./db py start.py
open -a "Microsoft Edge" http://127.0.0.1:19312/
