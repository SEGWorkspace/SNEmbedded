#!/usr/bin/env sh
# Builds out/hmisim-client.jar with plain javac (JDK 17+) and runs the JSON self-test.
set -e
cd "$(dirname "$0")"
rm -rf out && mkdir -p out/classes out/test
javac --release 17 -Xlint:all -Werror -d out/classes $(find src/main/java -name '*.java')
javac --release 17 -Xlint:all -Werror -cp out/classes -d out/test $(find src/test/java -name '*.java')
java -cp out/classes:out/test com.magna.hmisim.JsonTest
jar --create --file out/hmisim-client.jar -C out/classes .
echo "built out/hmisim-client.jar"
