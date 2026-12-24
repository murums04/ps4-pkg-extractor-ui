cmake_minimum_required(VERSION 3.20)
project(MurumsPkgBackend LANGUAGES CXX)
set(CMAKE_CXX_STANDARD 23)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(WIN32)
    set(CMAKE_FIND_LIBRARY_SUFFIXES ".a")
    set(ZLIB_USE_STATIC_LIBS ON)
endif()
find_package(ZLIB REQUIRED)
find_package(Git REQUIRED)
find_path(CRYPTOPP_INCLUDE_DIR cryptopp/aes.h REQUIRED)
find_library(CRYPTOPP_LIBRARY NAMES cryptopp crypto++ REQUIRED)
set(UPSTREAM "${CMAKE_CURRENT_SOURCE_DIR}/../../vendor/shadps4plus")
set(PATCHES np-entry-padding.patch extraction-errors.patch)
configure_file("${UPSTREAM}/src/core/file_format/pkg.cpp" "${CMAKE_CURRENT_BINARY_DIR}/pkg.cpp" COPYONLY)
configure_file("${UPSTREAM}/src/core/file_format/pkg.h" "${CMAKE_CURRENT_BINARY_DIR}/core/file_format/pkg.h" COPYONLY)
configure_file("${UPSTREAM}/src/common/io_file.cpp" "${CMAKE_CURRENT_BINARY_DIR}/io_file.cpp" COPYONLY)
configure_file("${UPSTREAM}/src/common/io_file.h" "${CMAKE_CURRENT_BINARY_DIR}/common/io_file.h" COPYONLY)
configure_file("${UPSTREAM}/extractor/main.cpp" "${CMAKE_CURRENT_BINARY_DIR}/main.cpp" COPYONLY)
# Below the top of a work tree Git skips files outside its folder without an error, so the patches start at the top.
execute_process(
    COMMAND "${GIT_EXECUTABLE}" rev-parse --show-cdup
    WORKING_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}"
    OUTPUT_VARIABLE WORK_TREE_TOP
    OUTPUT_STRIP_TRAILING_WHITESPACE
    ERROR_QUIET
)
foreach(PATCH IN LISTS PATCHES)
    set(PATCH_PATH "${CMAKE_CURRENT_SOURCE_DIR}/${PATCH}")
    set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${PATCH_PATH}")
    execute_process(
        COMMAND "${GIT_EXECUTABLE}" apply --numstat --apply --unsafe-paths "--directory=${CMAKE_CURRENT_BINARY_DIR}"
                "${PATCH_PATH}"
        WORKING_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}/${WORK_TREE_TOP}"
        RESULT_VARIABLE PATCH_RESULT
        OUTPUT_VARIABLE PATCH_FILES
        ERROR_VARIABLE PATCH_ERROR
    )
    if(NOT PATCH_RESULT EQUAL 0 OR NOT PATCH_FILES)
        message(FATAL_ERROR "Git did not apply ${PATCH}. ${PATCH_ERROR}")
    endif()
endforeach()

add_executable(pkg_extractor
    "${CMAKE_CURRENT_BINARY_DIR}/main.cpp"
    "${CMAKE_CURRENT_BINARY_DIR}/pkg.cpp"
    "${UPSTREAM}/src/core/file_format/pkg_type.cpp"
    "${UPSTREAM}/src/core/crypto/crypto.cpp"
    "${CMAKE_CURRENT_BINARY_DIR}/io_file.cpp"
    "${UPSTREAM}/src/common/assert.cpp"
    "${UPSTREAM}/src/common/error.cpp"
    "${UPSTREAM}/src/common/path_util.cpp"
    "${UPSTREAM}/src/common/string_util.cpp"
)
target_include_directories(pkg_extractor PRIVATE "${CMAKE_CURRENT_BINARY_DIR}" "${UPSTREAM}/src" "${CRYPTOPP_INCLUDE_DIR}")
target_compile_options(pkg_extractor PRIVATE -include "${CMAKE_CURRENT_SOURCE_DIR}/compatibility.h")
# Out-of-range container access stops the process.
target_compile_definitions(pkg_extractor PRIVATE _GLIBCXX_ASSERTIONS _LIBCPP_HARDENING_MODE=_LIBCPP_HARDENING_MODE_FAST)
# MinGW guards no stack frame by default, Apple Clang only those with larger arrays.
target_compile_options(pkg_extractor PRIVATE -fstack-protector-strong)
target_link_libraries(pkg_extractor PRIVATE "${CRYPTOPP_LIBRARY}" ZLIB::ZLIB)
if(WIN32)
    target_compile_definitions(pkg_extractor PRIVATE _WIN32_WINNT=0x0A00 NTDDI_VERSION=0x0A000007)
    target_link_options(pkg_extractor PRIVATE -static -static-libgcc -static-libstdc++ -fstack-protector-strong
                        "$<$<CONFIG:Release>:-s>")
    target_link_libraries(pkg_extractor PRIVATE shell32 ole32 uuid ntdll)
endif()
if(APPLE)
    target_link_libraries(pkg_extractor PRIVATE "-framework CoreFoundation")
endif()
