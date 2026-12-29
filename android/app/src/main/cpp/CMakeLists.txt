# LibRaw and the small part of it Unveil uses, as one library. LIBRAW: LibRaw's source folder.
cmake_minimum_required(VERSION 3.22)
project(unveil_raw CXX)
set(CMAKE_CXX_STANDARD 17)
file(GLOB_RECURSE LIBRAW_SOURCES ${LIBRAW}/src/*.cpp)
list(FILTER LIBRAW_SOURCES EXCLUDE REGEX "_ph\\.cpp$")      # stand-ins for parts left out of a build: nothing is
add_library(unveil_raw SHARED unveil_raw.cpp ${LIBRAW_SOURCES})
target_include_directories(unveil_raw PRIVATE ${LIBRAW})
# without the JPEG library: only lossy DNG files and a few old Kodak cameras need it
target_compile_definitions(unveil_raw PRIVATE LIBRAW_NODLL NO_JPEG NO_JASPER NO_LCMS)
target_compile_options(unveil_raw PRIVATE -w -O2 -fvisibility=hidden)
if(ANDROID)
  target_link_options(unveil_raw PRIVATE -Wl,-z,max-page-size=16384)
endif()
