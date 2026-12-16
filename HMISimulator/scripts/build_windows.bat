@echo off
rem Builds the engine (CMake + Visual Studio or MinGW), the C library, the C# app and SDK,
rem and the Java SDK. Run from a "Developer Command Prompt for VS 2022" for MSVC.
setlocal
cd /d "%~dp0\.."
cmake -S . -B build || exit /b 1
cmake --build build --config Release || exit /b 1
if exist build\Release\hmisim_tests.exe (build\Release\hmisim_tests.exe || exit /b 1) else (build\hmisim_tests.exe || exit /b 1)
where dotnet >nul 2>nul && (dotnet build windows\MagnaHmiSim.sln -c Release || exit /b 1)
where javac >nul 2>nul && (call java\build.bat || exit /b 1)
echo Done. Desktop app: windows\Magna.HmiSim.Desktop\bin\Release\net8.0-windows\MagnaHmiSimulator.exe
