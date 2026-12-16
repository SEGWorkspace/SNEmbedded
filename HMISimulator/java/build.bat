@echo off
rem Builds out\hmisim-client.jar with plain javac (JDK 17+) and runs the JSON self-test.
setlocal
cd /d "%~dp0"
if exist out rmdir /s /q out
mkdir out\classes out\test
dir /s /b src\main\java\*.java > out\main.txt
dir /s /b src\test\java\*.java > out\test.txt
javac --release 17 -Xlint:all -Werror -d out\classes @out\main.txt || exit /b 1
javac --release 17 -Xlint:all -Werror -cp out\classes -d out\test @out\test.txt || exit /b 1
java -cp out\classes;out\test com.magna.hmisim.JsonTest || exit /b 1
jar --create --file out\hmisim-client.jar -C out\classes . || exit /b 1
echo built out\hmisim-client.jar
