cmake_minimum_required(VERSION 3.16)
project(MagnaHmiHilSimulator VERSION 1.0.0 LANGUAGES C CXX)

# Magna HMI HIL Simulator
#   engine/   C++20 engine + hmisim command line (Linux, Windows, DRIVE Thor / Jetson ARM64)
#   target/c  C99 target-side library, reference receiver and fake ECU
# The web panel (TypeScript), the Windows app (C#) and the Java SDK have their own builds.

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_C_STANDARD 99)
set(CMAKE_C_STANDARD_REQUIRED ON)
if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
  set(CMAKE_BUILD_TYPE Release)
endif()

option(HMISIM_BUILD_TESTS "Build unit and integration tests" ON)
option(HMISIM_WARNINGS_AS_ERRORS "Treat warnings as errors" OFF)

find_package(Threads REQUIRED)

if(MSVC)
  set(HMISIM_WARN /W4 /permissive- /utf-8)
  add_compile_definitions(_CRT_SECURE_NO_WARNINGS)
else()
  set(HMISIM_WARN -Wall -Wextra -Wpedantic)
endif()
if(HMISIM_WARNINGS_AS_ERRORS)
  list(APPEND HMISIM_WARN $<IF:$<C_COMPILER_ID:MSVC>,/WX,-Werror>)
endif()

# ---------------------------------------------------------------- engine library
add_library(hmisim_core STATIC
  engine/src/json.cpp
  engine/src/signal_db.cpp
  engine/src/codec.cpp
  engine/src/protocol.cpp
  engine/src/net.cpp
  engine/src/transport.cpp
  engine/src/engine.cpp
  engine/src/scenario.cpp
  engine/src/control_server.cpp
  engine/src/ecu_rules.cpp
  engine/src/connector.cpp
  engine/src/mapper.cpp)
target_include_directories(hmisim_core PUBLIC engine/include)
target_compile_options(hmisim_core PRIVATE ${HMISIM_WARN})
target_link_libraries(hmisim_core PUBLIC Threads::Threads)
if(WIN32)
  target_link_libraries(hmisim_core PUBLIC ws2_32 winmm)
endif()

add_executable(hmisim engine/apps/hmisim_main.cpp)
target_link_libraries(hmisim PRIVATE hmisim_core)
target_compile_options(hmisim PRIVATE ${HMISIM_WARN})
if(MINGW)
  target_link_options(hmisim PRIVATE -static)
endif()

# ---------------------------------------------------------------- C99 target library
add_library(hmi_target STATIC target/c/src/hmi_target.c)
target_include_directories(hmi_target PUBLIC target/c/include)
target_compile_options(hmi_target PRIVATE ${HMISIM_WARN})

# generated PDU tables for the default database (see `hmisim export-c`)
add_executable(hmi_thor_receiver target/c/examples/thor_receiver.c target/c/generated/hmi_db.c)
target_include_directories(hmi_thor_receiver PRIVATE target/c/generated)
target_link_libraries(hmi_thor_receiver PRIVATE hmi_target)
add_executable(hmi_fake_ecu target/c/examples/fake_ecu.c target/c/generated/hmi_db.c)
target_include_directories(hmi_fake_ecu PRIVATE target/c/generated)
target_link_libraries(hmi_fake_ecu PRIVATE hmi_target)
foreach(t hmi_thor_receiver hmi_fake_ecu)
  if(WIN32)
    target_link_libraries(${t} PRIVATE ws2_32)
  endif()
  if(NOT WIN32)
    target_link_libraries(${t} PRIVATE m)
  endif()
endforeach()

# ---------------------------------------------------------------- tests
if(HMISIM_BUILD_TESTS)
  enable_testing()
  add_executable(hmisim_tests engine/tests/test_main.cpp)
  target_link_libraries(hmisim_tests PRIVATE hmisim_core)
  target_compile_definitions(hmisim_tests PRIVATE HMISIM_SOURCE_DIR="${CMAKE_SOURCE_DIR}")
  add_test(NAME engine_unit_and_integration COMMAND hmisim_tests)

  add_executable(hmi_target_tests target/c/tests/test_target.c target/c/generated/hmi_db.c)
  target_include_directories(hmi_target_tests PRIVATE target/c/generated)
  target_link_libraries(hmi_target_tests PRIVATE hmi_target)
  if(NOT WIN32)
    target_link_libraries(hmi_target_tests PRIVATE m)
  endif()
  add_test(NAME target_c_library COMMAND hmi_target_tests)
endif()

install(TARGETS hmisim hmi_thor_receiver hmi_fake_ecu RUNTIME DESTINATION bin)
install(DIRECTORY config scenarios DESTINATION share/hmisim)
install(DIRECTORY web/dist/ DESTINATION share/hmisim/web/dist OPTIONAL)
