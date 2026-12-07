# Research-only targets: no linkage into firo_node.
option(BUILD_SPARKPQ_RESEARCH "Build isolated Spark PQ research tools." OFF)
if(BUILD_SPARKPQ_RESEARCH)
  set(SPARKPQ_BUILD_TESTS ON)
  set(SPARKPQ_BUILD_EXAMPLES ON)
  set(SPARKPQ_BUILD_STERN_EXPERIMENT ON)
  add_subdirectory(libsparkpq EXCLUDE_FROM_ALL)
  add_executable(sparkpq_firo_smoke EXCLUDE_FROM_ALL libsparkpq/firo_smoke.cpp)
  target_link_libraries(sparkpq_firo_smoke PRIVATE sparkpq::sparkpq core_interface)
  target_include_directories(sparkpq_firo_smoke PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}")
  add_custom_target(sparkpq_firo_check
    COMMAND $<TARGET_FILE:sparkpq_tests>
    COMMAND $<TARGET_FILE:sparkpq_research_tests>
    COMMAND $<TARGET_FILE:sparkpq_firo_smoke>
    COMMAND $<TARGET_FILE:sparkpq_stern_tests>
    DEPENDS sparkpq_tests sparkpq_research_tests sparkpq_firo_smoke sparkpq_stern_tests
    USES_TERMINAL VERBATIM)
endif()
