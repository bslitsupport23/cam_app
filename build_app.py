"""Simple PyInstaller build script - cross-platform compatible."""
import subprocess
import sys
import os

def build_exe():
    """Build standalone MeetingRecorder.exe"""

    print("=" * 60)
    print("Building MeetingRecorder.exe")
    print("=" * 60)
    print()

    # PyInstaller arguments
    args = [
        'pyinstaller',
        '--clean',
        '--noconfirm',
        '--name=MeetingRecorder',
        '--windowed',
        '--onefile',
        '--add-data=models;models',
        '--hidden-import=cv2',
        '--hidden-import=numpy',
        '--hidden-import=PySide6.QtCore',
        '--hidden-import=PySide6.QtGui',
        '--hidden-import=PySide6.QtWidgets',
        '--hidden-import=sounddevice',
        '--hidden-import=soundfile',
        '--hidden-import=mediapipe',
        '--hidden-import=webrtcvad',
        'main.py'
    ]

    print("Running PyInstaller...")
    print(" ".join(args))
    print()

    result = subprocess.run(args, cwd=os.getcwd())

    if result.returncode != 0:
        print("\nERROR: Build failed!")
        sys.exit(1)

    # Check if .exe was created
    exe_path = os.path.join('dist', 'MeetingRecorder.exe')
    if os.path.exists(exe_path):
        size_mb = os.path.getsize(exe_path) / (1024 * 1024)
        print()
        print("=" * 60)
        print("SUCCESS!")
        print("=" * 60)
        print(f"MeetingRecorder.exe created: {size_mb:.1f} MB")
        print(f"Location: {os.path.abspath(exe_path)}")
        return 0
    else:
        print("\nERROR: .exe not found after build!")
        sys.exit(1)

if __name__ == '__main__':
    sys.exit(build_exe())
