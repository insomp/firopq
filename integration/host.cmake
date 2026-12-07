# Research-only targets: no linkage into firo_node.
option(BUILD_SPARKPQ_RESEARCH "Build isolated Spark PQ research tools." OFF)
if(BUILD_SPARKPQ_RESEARCH)
  set(SPARKPQ_BUILD_TESTS ON)
  set(SPARKPQ_BUILD_EXAMPLES ON)
  add_subdirectory(libsparkpq EXCLUDE_FROM_ALL)
  add_executable(sparkpq_firo_smoke EXCLUDE_FROM_ALL libsparkpq/firo_smoke.cpp)
  target_link_libraries(sparkpq_firo_smoke PRIVATE sparkpq::sparkpq core_interface)
  target_include_directories(sparkpq_firo_smoke PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}")
  if(TARGET sparkpq_native_bloom_tests)
    add_custom_target(sparkpq_firo_native_check
      COMMAND $<TARGET_FILE:sparkpq_native_bloom_tests>
      DEPENDS sparkpq_native_bloom_tests USES_TERMINAL VERBATIM)
  endif()
  add_custom_target(sparkpq_firo_check
    COMMAND $<TARGET_FILE:sparkpq_tests>
    COMMAND $<TARGET_FILE:sparkpq_research_tests>
    COMMAND $<TARGET_FILE:sparkpq_confidential_tests>
    COMMAND $<TARGET_FILE:sparkpq_firo_smoke>
    DEPENDS sparkpq_tests sparkpq_research_tests sparkpq_confidential_tests sparkpq_firo_smoke
    USES_TERMINAL VERBATIM)
endif()
