<img width="1920" height="1080" alt="Preview" src="Preview.png" />

## About
This application/script was made so I could run a game and automate the kill processes of current running apps and restore them after I am done gaming. I have an old GPU and running lumabar or wacOS (a rust based mac shell for Windows) sometimes slows down my computer
and found no solution to the problem so I made one.

## Usage
To run it, install the dependencies and launch the file from its directory (new terminal at folder on right click)

python -m pip install pyinstaller

pip install PyQt6 psutil

pythonw game_mode.py

To create gamemode.exe so you can pin it to your taskbar or start menu start a terminal at the folder with right click and run this command

python -m PyInstaller --noconsole --onefile --name "Game Mode" game_mode.py

Claude artifact
https://claude.ai/share/171d9013-80cc-4bfa-abe5-5b2ef3521f8a


