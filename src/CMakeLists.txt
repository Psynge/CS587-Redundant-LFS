include_directories(${CMAKE_SOURCE_DIR} ${CMAKE_CURRENT_BINARY_DIR})

if (ENABLE_LFS_C_LIBRARY)
    add_library(lfs SHARED
                lfs_impl.c)
    configure_file(lfs-c.py lfs.py @ONLY)
else (ENABLE_LFS_C_LIBRARY)
    configure_file(lfs-py.py lfs.py @ONLY)
endif (ENABLE_LFS_C_LIBRARY)
