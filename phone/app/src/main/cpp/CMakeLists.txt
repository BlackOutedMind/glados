cmake_minimum_required(VERSION 3.22.1)
project(glados C CXX)

set(LIB tensorflow/lite/experimental/microfrontend/lib)
file(GLOB FRONTEND ${LIB}/*.c ${LIB}/*.cc)
add_library(glados SHARED ${FRONTEND} kissfft/kiss_fft.c kissfft/tools/kiss_fftr.c glados.cpp)
target_include_directories(glados PRIVATE . kissfft)
# TensorFlow's own build sets the 16-bit mode only for its C++ copy of kissfft, and so does this.
set(CMAKE_CXX_FLAGS "${CMAKE_CXX_FLAGS} -DFIXED_POINT=16")
