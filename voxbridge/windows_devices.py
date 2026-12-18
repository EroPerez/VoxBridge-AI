"""List WASAPI devices via the built-in native adapter executable."""
import subprocess
from pathlib import Path
import sys
def main():
    if sys.platform!="win32":
        print("Windows device listing requires Windows.",file=sys.stderr);return 1
    binary=Path(__file__).resolve().parents[1]/"build/voxbridge-wasapi.exe"
    if not binary.is_file():
        print("Build the Windows adapter first using adapters/windows/build.ps1.",file=sys.stderr);return 1
    return subprocess.call([str(binary),"devices"])
if __name__=="__main__":sys.exit(main())
