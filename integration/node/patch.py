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
replace("primitives/transaction.h","    TRANSACTION_SPARK_V2 = 11,","    TRANSACTION_SPARK_V2 = 11,\n    TRANSACTION_MINT_PQ = 12,\n    TRANSACTION_SPEND_PQ = 13,")
replace("validation.cpp",'#include "validation.h"','#include "validation.h"\n#ifdef SPARKPQ_NODE_LAB\n#include "pq_node.h"\n#endif')
replace("validation.cpp",'    bool allowEmptyTxInOut = false;','#ifdef SPARKPQ_NODE_LAB\n    if (!pqnode::CheckShape(tx, state)) return false;\n#endif\n    bool allowEmptyTxInOut = false;')
replace("validation.cpp","                tx.nType != TRANSACTION_SPARK_V2) {","                tx.nType != TRANSACTION_SPARK_V2\n#ifdef SPARKPQ_NODE_LAB\n                && !(pqnode::enabled() && (tx.nType == TRANSACTION_MINT_PQ || tx.nType == TRANSACTION_SPEND_PQ))\n#endif\n                ) {")
replace("validation.cpp","        if (!Consensus::CheckTxInputs(tx, state, inputs, GetSpendHeight(inputs)))\n            return false;","        if (!Consensus::CheckTxInputs(tx, state, inputs, GetSpendHeight(inputs)))\n            return false;\n#ifdef SPARKPQ_NODE_LAB\n        if (!pqnode::CheckInputs(tx, state, inputs)) return false;\n#endif")
replace("evo/specialtx.cpp",'    case TRANSACTION_ALIAS:', '#ifdef SPARKPQ_NODE_LAB\n    case TRANSACTION_MINT_PQ:\n    case TRANSACTION_SPEND_PQ:\n        return Params().NetworkIDString() == "regtest";\n#endif\n    case TRANSACTION_ALIAS:',3)
replace("rpc/register.h","    RegisterRawTransactionRPCCommands(tableRPC);","    RegisterRawTransactionRPCCommands(tableRPC);\n#ifdef SPARKPQ_NODE_LAB\n    pqnode::RegisterRPC(tableRPC);\n#endif")
replace("rpc/register.h",'class CRPCTable;','class CRPCTable;\n#ifdef SPARKPQ_NODE_LAB\nnamespace pqnode { void RegisterRPC(CRPCTable&); }\n#endif')
# Keep invoice reservations independent from wallet transaction ordering.
replace("wallet/wallet.h","    int64_t nOrderPosNext;","    int64_t nOrderPosNext;\n    uint64_t nPQInvoiceNext{0};")
replace("wallet/wallet.h","        nOrderPosNext = 0;","        nOrderPosNext = 0;\n        nPQInvoiceNext = 0;")
replace("wallet/walletdb.h","    bool WriteOrderPosNext(int64_t nOrderPosNext);","    bool WriteOrderPosNext(int64_t nOrderPosNext);\n    bool WritePQInvoiceNext(uint64_t next);")
replace("wallet/walletdb.cpp","bool CWalletDB::WriteDefaultKey(const CPubKey& vchPubKey)","bool CWalletDB::WritePQInvoiceNext(uint64_t next)\n{\n    nWalletDBUpdateCounter++;\n    return Write(std::string(\"pqinvoice-next-v1\"), next);\n}\n\nbool CWalletDB::WriteDefaultKey(const CPubKey& vchPubKey)")
replace("wallet/walletdb.cpp",'        else if (strType == "orderposnext")','        else if (strType == "pqinvoice-next-v1")\n        {\n            ssValue >> pwallet->nPQInvoiceNext;\n            if (pwallet->nPQInvoiceNext > 4096) return false;\n        }\n        else if (strType == "orderposnext")')
for name in ("pq_node.h","pq_node.cpp","pq_wallet.inc"):
    shutil.copyfile(here/name,src/name)
with (src/"CMakeLists.txt").open("a") as f:
    f.write('''\noption(BUILD_SPARKPQ_NODE_LAB "Enable incompatible isolated regtest PQ pool" OFF)
if(BUILD_SPARKPQ_NODE_LAB)
  if(NOT TARGET sparkpq_bloom_experiment)
    message(FATAL_ERROR "BUILD_SPARKPQ_NODE_LAB requires native BLOOM research targets")
  endif()
  target_sources(firo_node PRIVATE pq_node.cpp)
  target_link_libraries(firo_node PRIVATE sparkpq_bloom_experiment)
  # RegisterAllCoreRPCCommands is inline, invoked from init.cpp.
  target_compile_definitions(firo_node PRIVATE SPARKPQ_NODE_LAB)
  if(TARGET sparkpq_bloom_wallet AND TARGET firo_wallet)
    target_link_libraries(firo_node PRIVATE sparkpq_bloom_wallet)
    target_compile_definitions(firo_node PRIVATE SPARKPQ_NATIVE_WALLET)
  endif()
endif()
''')
