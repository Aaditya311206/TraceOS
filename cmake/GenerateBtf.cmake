execute_process(COMMAND "${BPFTOOL}" btf dump file "${BTF}" format c
    OUTPUT_FILE "${OUTPUT}.partial" RESULT_VARIABLE result)
if(NOT result EQUAL 0)
    message(FATAL_ERROR "bpftool failed to generate vmlinux.h: ${result}")
endif()
file(RENAME "${OUTPUT}.partial" "${OUTPUT}")
