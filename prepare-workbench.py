"""独立构建本机工作台。"""
from pathlib import Path
import subprocess

root = Path(__file__).resolve().parent
subprocess.run(["docker", "compose", "build", "workbench"], cwd=root, check=True)
