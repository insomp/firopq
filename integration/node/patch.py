#!/usr/bin/env python3
"""Apply exact-context local-network-only native node hooks to prepared Firo."""
import pathlib
import shutil
import sys

root = pathlib.Path(sys.argv[1])
src = root / "src"
here = pathlib.Path(__file__).resolve().parent
def replace(path, old, new, count=1):
    p = src / path
    s = p.read_text()
    if s.count(old) != count:
        raise SystemExit(f"unexpected pinned Firo source context: {path}: {old[:90]}")
    p.write_text(s.replace(old,new))
replace("primitives/transaction.h","    TRANSACTION_SPARK_V2 = 11,","    TRANSACTION_SPARK_V2 = 11,\n    TRANSACTION_MINT_PQ_OFFLINE = 14,\n    TRANSACTION_SPEND_PQ_OFFLINE = 15,\n    TRANSACTION_MINT_PQ_THRESHOLD = 16,\n    TRANSACTION_SPEND_PQ_THRESHOLD = 17,\n    TRANSACTION_MINT_PQ_PACKED = 18,\n    TRANSACTION_SPEND_PQ_PACKED = 19,\n    TRANSACTION_MINT_PQ_ASSET = 20,\n    TRANSACTION_SPEND_PQ_ASSET = 21,\n    TRANSACTION_MINT_PQ_ASSET_V6 = 22,\n    TRANSACTION_SPEND_PQ_ASSET_V6 = 23,\n    TRANSACTION_SPEND_PQ_ASSET_SHARED = 24,\n    TRANSACTION_SPEND_PQ_ASSET_SINGLE = 25,\n    TRANSACTION_CLAIM_PQ_TOKEN_FEE = 26,")
replace("validation.cpp",'#include "validation.h"','#include "validation.h"\n#ifdef SPARKPQ_NODE_LAB\n#include "pq_node.h"\n#endif')
replace("validation.cpp",'    bool allowEmptyTxInOut = false;','#ifdef SPARKPQ_NODE_LAB\n    if (!pqnode::CheckShape(tx, state)) return false;\n#endif\n    bool allowEmptyTxInOut = false;')
replace("validation.cpp","                tx.nType != TRANSACTION_SPARK_V2) {","                tx.nType != TRANSACTION_SPARK_V2\n#ifdef SPARKPQ_NODE_LAB\n                && !(pqnode::enabled() && (tx.nType == TRANSACTION_MINT_PQ_OFFLINE || tx.nType == TRANSACTION_SPEND_PQ_OFFLINE || tx.nType == TRANSACTION_MINT_PQ_THRESHOLD || tx.nType == TRANSACTION_SPEND_PQ_THRESHOLD || tx.nType == TRANSACTION_MINT_PQ_PACKED || tx.nType == TRANSACTION_SPEND_PQ_PACKED || tx.nType == TRANSACTION_MINT_PQ_ASSET || tx.nType == TRANSACTION_SPEND_PQ_ASSET || tx.nType == TRANSACTION_MINT_PQ_ASSET_V6 || tx.nType == TRANSACTION_SPEND_PQ_ASSET_V6 || tx.nType == TRANSACTION_SPEND_PQ_ASSET_SHARED || tx.nType == TRANSACTION_SPEND_PQ_ASSET_SINGLE || tx.nType == TRANSACTION_CLAIM_PQ_TOKEN_FEE))\n#endif\n                ) {")
replace("validation.cpp","        if (!Consensus::CheckTxInputs(tx, state, inputs, GetSpendHeight(inputs)))\n            return false;","        if (!Consensus::CheckTxInputs(tx, state, inputs, GetSpendHeight(inputs)))\n            return false;\n#ifdef SPARKPQ_NODE_LAB\n        if (!pqnode::CheckInputs(tx, state, inputs)) return false;\n#endif")
replace("evo/specialtx.cpp",'    case TRANSACTION_ALIAS:', '#ifdef SPARKPQ_NODE_LAB\n    case TRANSACTION_MINT_PQ_OFFLINE:\n    case TRANSACTION_SPEND_PQ_OFFLINE:\n    case TRANSACTION_MINT_PQ_THRESHOLD:\n    case TRANSACTION_SPEND_PQ_THRESHOLD:\n    case TRANSACTION_MINT_PQ_PACKED:\n    case TRANSACTION_SPEND_PQ_PACKED:\n    case TRANSACTION_MINT_PQ_ASSET:\n    case TRANSACTION_SPEND_PQ_ASSET:\n    case TRANSACTION_MINT_PQ_ASSET_V6:\n    case TRANSACTION_SPEND_PQ_ASSET_V6:\n    case TRANSACTION_SPEND_PQ_ASSET_SHARED:\n    case TRANSACTION_SPEND_PQ_ASSET_SINGLE:\n    case TRANSACTION_CLAIM_PQ_TOKEN_FEE:\n        return Params().NetworkIDString() == "regtest";\n#endif\n    case TRANSACTION_ALIAS:',3)
replace("rpc/register.h","    RegisterRawTransactionRPCCommands(tableRPC);","    RegisterRawTransactionRPCCommands(tableRPC);\n#ifdef SPARKPQ_NODE_LAB\n    pqnode::RegisterRPC(tableRPC);\n#endif")
replace("rpc/register.h",'class CRPCTable;','class CRPCTable;\n#ifdef SPARKPQ_NODE_LAB\nnamespace pqnode { void RegisterRPC(CRPCTable&); }\n#endif')
# Larger proof payload and block weight, ONLY in the isolated experimental regtest.
replace("validation.cpp","    if (nTxHeight < consensus.nSigmaEndBlock) {","#ifdef SPARKPQ_NODE_LAB\n    if (pqnode::IsOffline(tx)) { /* shape hook already enforces bounded offline payload */ } else\n#endif\n    if (nTxHeight < consensus.nSigmaEndBlock) {")
replace("validation.cpp","    if (GetBlockWeight(block) > MAX_BLOCK_WEIGHT) {","#ifdef SPARKPQ_NODE_LAB\n    if (!pqnode::CheckFeePayee(block, state)) return false;\n#endif\n    if (GetBlockWeight(block) >\n#ifdef SPARKPQ_NODE_LAB\n        pqnode::MaxBlockWeight()\n#else\n        MAX_BLOCK_WEIGHT\n#endif\n        ) {")
replace("miner.cpp",'#include "miner.h"','#include "miner.h"\n#ifdef SPARKPQ_NODE_LAB\n#include "pq_node.h"\n#endif')
replace("miner.cpp","    nBlockMaxWeight = DEFAULT_BLOCK_MAX_WEIGHT;","    nBlockMaxWeight = DEFAULT_BLOCK_MAX_WEIGHT;\n#ifdef SPARKPQ_NODE_LAB\n    if (pqnode::enabled()) nBlockMaxWeight = pqnode::MaxBlockWeight()-4000;\n#endif")
replace("miner.cpp","(MAX_BLOCK_WEIGHT-4000), nBlockMaxWeight)","(\n#ifdef SPARKPQ_NODE_LAB\n        pqnode::MaxBlockWeight()-4000\n#else\n        MAX_BLOCK_WEIGHT-4000\n#endif\n        ), nBlockMaxWeight)")
for name in ("pq_node.h","pq_node.cpp","pq_wallet.inc","pq_threshold.inc","pq_asset.inc","pq_fee_state_test.cpp"):
    shutil.copyfile(here/name,src/name)
with (src/"CMakeLists.txt").open("a") as f:
    f.write('''\noption(BUILD_SPARKPQ_NODE_LAB "Enable incompatible isolated regtest PQ pool" OFF)
if(BUILD_SPARKPQ_NODE_LAB)
  if(NOT TARGET sparkpq_bloom_experiment)
    message(FATAL_ERROR "BUILD_SPARKPQ_NODE_LAB requires native BLOOM research targets")
  endif()
  if(NOT TARGET sparkpq_joint_asset_lab)
    message(FATAL_ERROR "The joint proof RPC laboratory currently requires a Linux build")
  endif()
  if(BUILD_TESTS AND TARGET firod)
    add_executable(sparkpq_fee_state_tests EXCLUDE_FROM_ALL pq_fee_state_test.cpp)
    get_target_property(firo_daemon_libs firod LINK_LIBRARIES)
    target_link_libraries(sparkpq_fee_state_tests PRIVATE ${firo_daemon_libs} sparkpq_bloom_experiment sparkpq_joint_asset_lab)
    apply_wrapped_exception_flags(sparkpq_fee_state_tests)
    add_test(NAME sparkpq_fee_state_tests COMMAND sparkpq_fee_state_tests)
  endif()
  target_sources(firo_node PRIVATE pq_node.cpp)
  target_link_libraries(firo_node PRIVATE sparkpq_bloom_experiment sparkpq_joint_asset_lab)
  # RegisterAllCoreRPCCommands is inline, invoked from init.cpp.
  target_compile_definitions(firo_node PRIVATE SPARKPQ_NODE_LAB)
  if(TARGET sparkpq_bloom_wallet AND TARGET firo_wallet)
    target_link_libraries(firo_node PRIVATE sparkpq_bloom_wallet)
    target_compile_definitions(firo_node PRIVATE SPARKPQ_NATIVE_WALLET)
  endif()
endif()
''')

