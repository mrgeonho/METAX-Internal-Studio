@echo off
cd /d "%~dp0"
where git >nul 2>nul || goto fail
if exist .git goto fail
git init -b main || goto fail
git add app.py core.py static requirements.txt Dockerfile .dockerignore .gitignore README.md RAILWAY_SETUP.txt || goto fail
git commit -m "METAX V1.4 Railway deployment" || goto fail
git remote add origin https://github.com/mrgeonho/METAX-Internal-Studio.git || goto fail
git push -u origin main || goto fail
pause
exit /b 0
:fail
echo Upload failed. Check Git installation, identity, authentication and repository status. No force push used.
pause
exit /b 1
