@echo off
rem Daily tesseract Librarian sweep.
rem Remove with: schtasks /delete /tn tesseract-librarian /f
rem Before scheduling: run once with --dry-run, review, then once with
rem --confirm-first-run. A never-swept vault refuses an applying run.
rem Needs TESSERACT_VAULT_PATH (the vault root) set for the scheduled task.
if "%TESSERACT_VAULT_PATH%"=="" (
    echo TESSERACT_VAULT_PATH is not set: set it to the vault root before scheduling this task.
    exit /b 1
)
set TESSERACT_EXTRACTOR=claude
rem unattended extraction reads clipped web content: run the CLI with no tools
set TESSERACT_EXTRACTOR_NO_TOOLS=1
if not exist "%USERPROFILE%\.tesseract-mcp" mkdir "%USERPROFILE%\.tesseract-mcp"
"%~dp0..\.venv\Scripts\python.exe" -m tesseract_mcp.librarian "%TESSERACT_VAULT_PATH%" >> "%USERPROFILE%\.tesseract-mcp\librarian-task.log" 2>&1
