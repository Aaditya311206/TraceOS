find_package(PkgConfig REQUIRED)
pkg_check_modules(LIBBPF REQUIRED IMPORTED_TARGET libbpf>=1.0)
find_program(TRACEOS_CLANG NAMES clang REQUIRED)
find_program(TRACEOS_BPFTOOL NAMES bpftool REQUIRED)
set(TRACEOS_BTF "/sys/kernel/btf/vmlinux" CACHE FILEPATH "Target kernel BTF input")
if(NOT EXISTS "${TRACEOS_BTF}")
    message(FATAL_ERROR "Kernel BTF unavailable. Build with TRACEOS_EBPF=OFF for procfs.")
endif()

set(bpf_header "${CMAKE_CURRENT_BINARY_DIR}/vmlinux.h")
add_custom_command(OUTPUT "${bpf_header}"
    COMMAND "${CMAKE_COMMAND}" "-DBPFTOOL=${TRACEOS_BPFTOOL}" "-DBTF=${TRACEOS_BTF}"
            "-DOUTPUT=${bpf_header}" -P "${CMAKE_CURRENT_SOURCE_DIR}/cmake/GenerateBtf.cmake"
    DEPENDS "${TRACEOS_BTF}" cmake/GenerateBtf.cmake VERBATIM)

set(bpf_include_args)
foreach(directory IN LISTS LIBBPF_INCLUDE_DIRS)
    list(APPEND bpf_include_args "-I${directory}")
endforeach()
set(bpf_objects)
foreach(family IN ITEMS scheduler syscalls block tcp)
    string(TOUPPER "${family}" family_define)
    set(object "${CMAKE_CURRENT_BINARY_DIR}/traceos-${family}.bpf.o")
    add_custom_command(OUTPUT "${object}"
        COMMAND "${TRACEOS_CLANG}" -target bpf -O2 -g -std=gnu17 -Wall -Wextra -Werror
                "-DTRACEOS_${family_define}=1"
                -isystem "${CMAKE_CURRENT_BINARY_DIR}" "-I${CMAKE_CURRENT_SOURCE_DIR}/include"
                ${bpf_include_args} -c "${CMAKE_CURRENT_SOURCE_DIR}/bpf/traceos.bpf.c" -o "${object}"
        DEPENDS "${bpf_header}" bpf/traceos.bpf.c include/traceos/kernel_event.h VERBATIM)
    list(APPEND bpf_objects "${object}")
endforeach()
add_custom_target(traceos_bpf_objects DEPENDS ${bpf_objects})

add_executable(traceos-kernel src/collector/kernel.cpp)
target_link_libraries(traceos-kernel PRIVATE traceos_procfs PkgConfig::LIBBPF)
add_dependencies(traceos-kernel traceos_bpf_objects)
add_dependencies(traceos traceos-kernel)
if(BUILD_TESTING)
    find_package(Threads REQUIRED)
    add_executable(kernel_workload tests/kernel_workload.cpp)
    target_link_libraries(kernel_workload PRIVATE Threads::Threads)
endif()
