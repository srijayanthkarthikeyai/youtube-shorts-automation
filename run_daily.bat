@echo off
cd /d "C:\Users\karthikeya\OneDrive\Desktop\projects\youtube-shorts-automation"
call ".venv\Scripts\activate.bat"
python main.py run --upload --privacy public >> "data\scheduler.log" 2>&1
