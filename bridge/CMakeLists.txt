# Builds the helper that lets the app talk to newer Sony cameras (A7 IV etc).
#
# 1. Download Sony's Camera Remote SDK for your system (Windows, Linux ARM64 or x86_64) from
#    https://support.d-imaging.sony.co.jp/app/sdk/en/index.html
# 2. Unzip the RemoteCli.zip inside it so this folder contains:  sdk/app/CRSDK/*.h  and  sdk/external/crsdk/*
#    (or pass -DCRSDK_DIR=/path/to/unzipped/sdk)
# 3. cmake -S . -B build && cmake --build build -j4
cmake_minimum_required(VERSION 3.16)
project(multicam_crsdk_bridge CXX)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

set(CRSDK_DIR "${CMAKE_CURRENT_SOURCE_DIR}/sdk" CACHE PATH "Unzipped Sony Camera Remote SDK")
if(NOT EXISTS "${CRSDK_DIR}/app/CRSDK/CameraRemote_SDK.h")
  message(FATAL_ERROR "Sony Camera Remote SDK not found in ${CRSDK_DIR}. See docs/sony-sdk.md")
endif()

add_executable(multicam-crsdk-bridge crsdk_bridge.cpp)
target_include_directories(multicam-crsdk-bridge PRIVATE "${CRSDK_DIR}/app")
target_link_directories(multicam-crsdk-bridge PRIVATE "${CRSDK_DIR}/external/crsdk")
if(WIN32)
  # Sony's Windows library is built for Unicode text.
  target_compile_definitions(multicam-crsdk-bridge PRIVATE UNICODE _UNICODE _CRT_SECURE_NO_WARNINGS)
  target_link_libraries(multicam-crsdk-bridge PRIVATE Cr_Core ws2_32)
else()
  # On ARM plain char has no negative values, which Sony's headers need (their own build does the same).
  target_compile_options(multicam-crsdk-bridge PRIVATE -fsigned-char)
  target_link_libraries(multicam-crsdk-bridge PRIVATE Cr_Core pthread dl)
endif()
# Find Sony's library files (and their adapter folder) next to the binary at run time.
set_target_properties(multicam-crsdk-bridge PROPERTIES BUILD_RPATH "$ORIGIN;${CRSDK_DIR}/external/crsdk"
  INSTALL_RPATH "$ORIGIN")
add_custom_command(TARGET multicam-crsdk-bridge POST_BUILD
  COMMAND ${CMAKE_COMMAND} -E copy_directory "${CRSDK_DIR}/external/crsdk" "$<TARGET_FILE_DIR:multicam-crsdk-bridge>")
