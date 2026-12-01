# CodeGuard Offline Demo

CodeGuard runs on this computer at `http://127.0.0.1:8000/`. The website and its scan API are local, so a Wi-Fi or internet connection is not needed to present or scan Python files.

## Before going to college

1. Keep the full CodeGuard project folder on the laptop, including `.venv`, `website.py`, `index.html`, `dataset`, and `sample_project_to_scan`.
2. While you still have internet, open the project and run a practice scan of `sample_project_to_scan`.
3. Keep a backup copy of the project folder on a USB drive. The existing Python environment is for this laptop; if you need to use another computer, install Python and the project requirements there beforehand.
4. Charge the laptop and keep it awake during the presentation.

## At the presentation

1. Double-click `Start_CodeGuard_Offline.bat` in the main project folder.
2. Wait for the browser to open CodeGuard. The address should start with `http://127.0.0.1:8000/`.
3. Choose **Scan a folder** and select the bundled `sample_project_to_scan` folder, or use **Paste one file**.
4. Keep the separate **CodeGuard server** window open until the demo is finished.

The BugsInPy source hyperlink on the Evaluation page needs internet if you click it. It is not needed to open CodeGuard, scan a folder, or show the saved benchmark results.

If the page does not open, check the server window for an error. If it says port 8000 is already in use, close the older CodeGuard server window and double-click the launcher again.

