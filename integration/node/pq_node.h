#pragma once
class CTransaction;
class CBlock;
class CValidationState;
class CCoinsViewCache;
class CRPCTable;
namespace pqnode {
bool enabled();
bool IsOffline(const CTransaction&);
unsigned MaxBlockWeight();
bool CheckShape(const CTransaction&, CValidationState&);
bool CheckFeePayee(const CBlock&, CValidationState&);
bool CheckInputs(const CTransaction&, CValidationState&,const CCoinsViewCache&);
void RegisterRPC(CRPCTable&);
}
