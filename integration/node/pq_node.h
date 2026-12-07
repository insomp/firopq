#pragma once
class CTransaction;
class CValidationState;
class CCoinsViewCache;
class CRPCTable;
namespace pqnode {
bool enabled();
bool CheckShape(const CTransaction&, CValidationState&);
bool CheckInputs(const CTransaction&, CValidationState&,const CCoinsViewCache&);
void RegisterRPC(CRPCTable&);
}
