#include "pq_node.h"
#include "chainparams.h"
#include "coins.h"
#include "consensus/validation.h"
#include "consensus/consensus.h"
#include "consensus/merkle.h"
#include "core_io.h"
#include "primitives/transaction.h"
#include "rpc/server.h"
#include "rpc/protocol.h"
#include "script/standard.h"
#include "hash.h"
#include "utilstrencodings.h"
#include "validation.h"
#include <carrier.hpp>
#include <charconv>
#include <joint_asset_lab.hpp>
#include <shielded_note.hpp>
#include <shielded_note_v6.hpp>
#include <shielded_transfer_v6.hpp>
#include <shielded_transfer_v7.hpp>
#include <shielded_transfer_v8.hpp>
#include <shielded_transfer.hpp>
#include <packed_wire.hpp>
#include <threshold_wire.hpp>
#include <string_view>
#include "base58.h"
#include "chain.h"
#include "primitives/block.h"
#include "crypto/sha256.h"
#include <optional>
#include <algorithm>
#include <stdexcept>
#include <type_traits>
#ifdef SPARKPQ_NATIVE_WALLET
#include "support/cleanse.h"
#include "wallet/wallet.h"
#include "wallet/walletdb.h"
#include "wallet/rpcwallet.h"
#include <wallet.hpp>
#endif

namespace pqnode {
namespace pq=sparkpq::native_bloom;
namespace pc=pq::carrier;
namespace {
void need(bool b,const char* e){if(!b)throw std::invalid_argument(e);}
bool typed(const CTransaction& t){return t.nType==TRANSACTION_MINT_PQ_OFFLINE||t.nType==TRANSACTION_SPEND_PQ_OFFLINE;}
pq::Seed seed(const uint256& h){pq::Seed s{};std::copy(h.begin(),h.end(),s.begin());return s;}
pq::Seed chain(){return seed(Params().GenesisBlock().GetHash());}
const pq::OfflineSuite& suite(){static const pq::OfflineSuite s(pc::setup_seed(chain(),2));return s;}
bool marker_any(const CScript& s){return s.size()==39&&s[0]==36&&s[1]=='P'&&s[2]=='Q'&&s[3]=='C'&&(s[4]==1||s[4]==2||s[4]==3||s[4]==4||s[4]==5||s[4]==6)&&s[37]==OP_DROP&&s[38]==OP_TRUE;}
bool marker(const CScript& s){return marker_any(s)&&s[4]==2;}
pq::Seed marker_root(const CScript& s){need(marker(s),"carrier script");pq::Seed a{};std::copy_n(s.begin()+5,32,a.begin());return a;}
CScript script(const pq::Seed& h){std::vector<unsigned char> p{'P','Q','C',2};p.insert(p.end(),h.begin(),h.end());return CScript()<<p<<OP_DROP<<OP_TRUE;}
bool ordinary_exit(const CScript& s){return !marker_any(s)&&!s.IsMint()&&!s.IsSparkNameFee()&&!s.IsUnspendable()&&s.IsNormalPaymentScript();}
struct Host {pc::Context ctx; pq::Amount old{}; pq::Seed prior{};};
Host host(const std::vector<CTxIn>& vin,const CCoinsViewCache& view){
 Host h;h.ctx.chain=chain();need(!vin.empty()&&vin.size()<=16,"input count");bool carrier=false,bootstrap=false;
 for(size_t i=0;i<vin.size();++i){const auto& in=vin[i];const auto& coin=view.AccessCoin(in.prevout);need(!coin.IsSpent()&&MoneyRange(coin.out.nValue),"missing input");
  h.ctx.prevouts.push_back(pq::funding_id(h.ctx.chain,seed(in.prevout.hash),in.prevout.n));
  need(!marker_any(coin.out.scriptPubKey)||marker(coin.out.scriptPubKey),"wrong carrier version");
  if(marker(coin.out.scriptPubKey)){need(i==0&&!carrier&&in.scriptSig.empty()&&in.scriptWitness.IsNull(),"carrier input");carrier=true;h.old=coin.out.nValue;h.prior=marker_root(coin.out.scriptPubKey);}
  else{if(i==0&&coin.IsCoinBase()&&coin.nHeight==1&&in.prevout.n==0)bootstrap=true;
   need(uint64_t(coin.out.nValue)<=pq::MAX_AMOUNT-h.ctx.funding,"funding overflow");h.ctx.funding+=coin.out.nValue;}}
 need(carrier||bootstrap,"requires singleton bootstrap or carrier");h.ctx.bootstrap=!carrier;
 return h;
}
pc::State transition(const pc::Transition& t,const Host& h){
 need(t.version==2,"offline payload version");
 need(t.before.value==h.old,"carrier amount");
 if(h.ctx.bootstrap)need(t.before.coins.empty()&&t.before.tags.empty(),"nonempty bootstrap");
 else need(pc::root(h.ctx.chain,t.before,2)==h.prior,"carrier state hash");
 return pc::apply(suite(),h.ctx,t);
}
std::vector<CTxOut> outputs(const pc::Transition& t,const pc::State& after){
 std::vector<CTxOut> v;v.emplace_back(CAmount(after.value),script(pc::root(chain(),after,2)));
 if(auto spend=std::get_if<pq::SpendPQ>(&t.op))for(auto& e:spend->exits){CScript s(e.script.begin(),e.script.end());need(ordinary_exit(s),"nontransparent exit");v.emplace_back(CAmount(e.amount),s);}
 return v;
}
std::vector<CTxIn> inputs(const UniValue& a){
 need(a.isArray()&&a.size()>=1&&a.size()<=16,"outpoints array");std::vector<CTxIn> v;
 for(size_t i=0;i<a.size();++i){auto& o=a[i];auto txid=ParseHashV(find_value(o,"txid"),"txid");auto n=find_value(o,"vout").get_int64();need(n>=0&&n<=0xffffffffLL,"vout");v.emplace_back(COutPoint(txid,uint32_t(n)));}
 return v;
}
#include "pq_threshold.inc"
#include "pq_asset.inc"
bool threshold_type(const CTransaction& tx) {
    return ThresholdV3::handles(tx) || PackedV4::handles(tx);
}
std::string hexctx(const pc::Context& c){
 pq::Bytes b(c.chain.begin(),c.chain.end());for(unsigned i=0;i<8;++i)b.push_back(uint8_t(c.funding>>(8*i)));
 b.push_back(c.bootstrap);b.push_back(uint8_t(c.prevouts.size()));for(auto& a:c.prevouts)b.insert(b.end(),a.begin(),a.end());return HexStr(b);
}
UniValue pqcontext(const JSONRPCRequest& r){
 if(r.fHelp||r.params.size()!=1)throw std::runtime_error("pqcontext \"outpoints JSON string\" (regtest only)");
 if(!enabled())throw JSONRPCError(RPC_INVALID_REQUEST,"PQ is regtest only");
 try{UniValue a;if(r.params[0].isStr())need(a.read(r.params[0].get_str()),"JSON");else a=r.params[0];auto v=inputs(a);
 LOCK(cs_main);auto h=host(v,*pcoinsTip);UniValue out(UniValue::VOBJ);
 out.pushKV("context",hexctx(h.ctx));out.pushKV("bootstrap",h.ctx.bootstrap);out.pushKV("funding_atomic",int64_t(h.ctx.funding));
 out.pushKV("pool_atomic",int64_t(h.old));out.pushKV("previous_root",HexStr(h.prior));return out;
 }catch(const std::exception& e){throw JSONRPCError(RPC_INVALID_PARAMETER,e.what());}
}
UniValue pqcreateraw(const JSONRPCRequest& r){
 if(r.fHelp||r.params.size()!=2)throw std::runtime_error("pqcreateraw \"outpoints JSON string\" \"payloadhex\" (regtest only; sign transparent funding with signrawtransaction)");
 if(!enabled())throw JSONRPCError(RPC_INVALID_REQUEST,"PQ is regtest only");
 try{UniValue a;if(r.params[0].isStr())need(a.read(r.params[0].get_str()),"JSON");else a=r.params[0];
 CMutableTransaction m;m.nVersion=3;m.vin=inputs(a);auto bytes=ParseHexV(r.params[1],"payload");auto t=pc::decode(bytes);
 m.nType=std::holds_alternative<pq::MintPQ>(t.op)?TRANSACTION_MINT_PQ_OFFLINE:TRANSACTION_SPEND_PQ_OFFLINE;m.vExtraPayload=bytes;
 LOCK(cs_main);auto h=host(m.vin,*pcoinsTip);m.vout=outputs(t,transition(t,h));return EncodeHexTx(CTransaction(m));
 }catch(const std::exception& e){throw JSONRPCError(RPC_INVALID_PARAMETER,e.what());}
}
UniValue pqinspect(const JSONRPCRequest& r){
 if(r.fHelp||r.params.size()!=1)throw std::runtime_error("pqinspect \"payloadhex\" (public coin metadata only)");
 if(!enabled())throw JSONRPCError(RPC_INVALID_REQUEST,"PQ is regtest only");
 try{auto t=pc::decode(ParseHexV(r.params[0],"payload"));UniValue out(UniValue::VOBJ),coins(UniValue::VARR);
 out.pushKV("previous_root",HexStr(pc::root(chain(),t.before,2)));
 out.pushKV("previous_pool_atomic",int64_t(t.before.value));out.pushKV("previous_coins",int(t.before.coins.size()));out.pushKV("previous_tags",int(t.before.tags.size()));
 std::visit([&](auto& tx){for(auto& c:tx.coins){UniValue v(UniValue::VOBJ);pq::Bytes key,cm;for(auto x:c.key){key.push_back(uint8_t(x));key.push_back(uint8_t(x>>8));}for(auto x:c.commitment){cm.push_back(uint8_t(x));cm.push_back(uint8_t(x>>8));}v.pushKV("key",HexStr(key));v.pushKV("commitment",HexStr(cm));v.pushKV("note",HexStr(c.note));coins.push_back(v);}},t.op);
 out.pushKV("coins",coins);return out;}catch(const std::exception& e){throw JSONRPCError(RPC_INVALID_PARAMETER,e.what());}
}
// Verification of a standalone research statement. This does not admit a
// transaction or consult/update the wallet or the coin pool.
UniValue pqverifyjointlab(const JSONRPCRequest& r) {
 if (r.fHelp || r.params.size()!=2)
  throw std::runtime_error("pqverifyjointlab \"statement_hex\" \"proof_hex\" (regtest only, standalone proof)");
 if (!enabled()) throw JSONRPCError(RPC_INVALID_REQUEST,"PQ research is regtest only");
 namespace joint = sparkpq::joint_lab;
 if (!r.params[0].isStr() || !r.params[1].isStr())
  throw JSONRPCError(RPC_INVALID_PARAMETER,"joint laboratory field length");
 const auto public_hex_length = r.params[0].get_str().size();
 if ((public_hex_length != 2 * joint::statement_bytes &&
      public_hex_length != 2 * joint::three_asset_statement_bytes) ||
     r.params[1].get_str().size() > 2 * joint::proof_limit)
  throw JSONRPCError(RPC_INVALID_PARAMETER,"joint laboratory field length");
 const auto statement=ParseHexV(r.params[0],"statement_hex");
 const auto proof=ParseHexV(r.params[1],"proof_hex");
 UniValue result(UniValue::VOBJ);
 result.pushKV("valid",UniValue(joint::verify(statement,proof)));
 result.pushKV("statement_bytes",int(statement.size()));
 result.pushKV("proof_bytes",int(proof.size()));
 result.pushKV("scope",std::string("standalone-research"));
 return result;
}
#ifdef SPARKPQ_NATIVE_WALLET
#include "pq_wallet.inc"
#endif
}
bool enabled(){return Params().NetworkIDString()=="regtest";}
bool IsOffline(const CTransaction& tx){return enabled()&&(typed(tx)||threshold_type(tx)||asset::handles(tx));}
unsigned MaxBlockWeight(){return enabled()?4000000U:MAX_BLOCK_WEIGHT;}
bool CheckFeePayee(const CBlock& block,CValidationState& state) {
 if(!enabled())return true;
 for(const auto& tx:block.vtx) {
  if(tx->nType==TRANSACTION_SPEND_PQ_ASSET_SINGLE && tx->vout.size()==2) {
   CTxDestination dest;
   const auto& reward=*block.vtx[0];
   if(reward.vout.empty() || !asset::miner_key(reward.vout[0].scriptPubKey,dest))
    return state.DoS(100,false,REJECT_INVALID,"pq-token-fee-miner-key");
   if(GetSerializeSize(reward,SER_NETWORK,PROTOCOL_VERSION|SERIALIZE_TRANSACTION_NO_WITNESS)>asset::max_coinbase_bytes)
    return state.DoS(100,false,REJECT_INVALID,"pq-token-fee-coinbase-size");
   break;
  }
 }
 return true;
}
bool CheckShape(const CTransaction& tx,CValidationState& state){
 if(!enabled()){if(typed(tx)||threshold_type(tx)||asset::handles(tx))return state.DoS(100,false,REJECT_INVALID,"pq-regtest-only");return true;}
 size_t count=0;for(auto& o:tx.vout)count+=marker_any(o.scriptPubKey);
 for(const auto& out:tx.vout)if(asset::is_receipt(out.scriptPubKey) && tx.nType!=TRANSACTION_SPEND_PQ_ASSET_SINGLE)
  return state.DoS(100,false,REJECT_INVALID,"pq-token-fee-receipt-type");
 if(asset::handles(tx)){
  const bool mint=tx.nType==TRANSACTION_MINT_PQ_ASSET || tx.nType==TRANSACTION_MINT_PQ_ASSET_V6;
  const bool claim=tx.nType==TRANSACTION_CLAIM_PQ_TOKEN_FEE;
  if(tx.nVersion!=3 || tx.IsCoinBase() || tx.HasNoRegularInputs() || tx.HasPrivateInputs() ||
     tx.IsSparkTransaction() || tx.IsZerocoinTransaction() || tx.IsSigmaMint() || tx.IsLelantusMint() ||
     tx.vin.size()!=(claim?2u:1u) || tx.vout.empty() || tx.vout.size()>((mint || tx.nType==TRANSACTION_SPEND_PQ_ASSET_SINGLE)?2u:1u) || count!=1 ||
     !(asset::V5::handles(tx) ? asset::V5::marker_matches(tx.vout[0].scriptPubKey) : asset::V6::marker_matches(tx.vout[0].scriptPubKey)) || tx.vExtraPayload.empty() || tx.vExtraPayload.size()>asset::max_payload)
   return state.DoS(100,false,REJECT_INVALID,"pq-asset-shape");
  return true;
 }
 if(threshold_type(tx)){
  if(tx.vout.empty())return state.DoS(100,false,REJECT_INVALID,"pq-threshold-shape");
  const CScript& carrier = tx.vout[0].scriptPubKey;
  const bool correct_marker = ThresholdV3::handles(tx)
      ? ThresholdV3::marker_matches(carrier) : PackedV4::marker_matches(carrier);
  if(tx.nVersion!=3||tx.IsCoinBase()||tx.HasNoRegularInputs()||tx.HasPrivateInputs()||tx.IsSparkTransaction()||tx.IsZerocoinTransaction()||tx.IsSigmaMint()||tx.IsLelantusMint()||
     count!=1||!correct_marker||tx.vExtraPayload.empty()||tx.vExtraPayload.size()>THRESHOLD_PAYLOAD||tx.vin.empty()||tx.vin.size()>2)
   return state.DoS(100,false,REJECT_INVALID,"pq-threshold-shape");
  return true;
 }
 if(!typed(tx))return count==0||state.DoS(100,false,REJECT_INVALID,"pq-carrier-type");
 if(tx.nVersion!=3||tx.IsCoinBase()||tx.HasNoRegularInputs()||tx.HasPrivateInputs()||tx.IsSparkTransaction()||tx.IsZerocoinTransaction()||tx.IsSigmaMint()||tx.IsLelantusMint()||
    tx.vout.empty()||count!=1||!marker(tx.vout[0].scriptPubKey)||tx.vExtraPayload.empty()||tx.vExtraPayload.size()>pc::MAX_PAYLOAD_OFFLINE||tx.vin.empty()||tx.vin.size()>16)
    return state.DoS(100,false,REJECT_INVALID,"pq-shape");
 return true;
}
bool CheckInputs(const CTransaction& tx,CValidationState& state,const CCoinsViewCache& view){
 if(!enabled())return (!typed(tx)&&!threshold_type(tx)&&!asset::handles(tx))||state.DoS(100,false,REJECT_INVALID,"pq-regtest-only");
 for(size_t i=0;i<tx.vin.size();++i)
  if(asset::is_receipt(view.AccessCoin(tx.vin[i].prevout).out.scriptPubKey) &&
     !(tx.nType==TRANSACTION_CLAIM_PQ_TOKEN_FEE && i==1))
   return state.DoS(100,false,REJECT_INVALID,"pq-token-fee-claim-required");
 if(asset::handles(tx)){
  try{
   const auto expected = asset::V5::handles(tx) ? asset::V5::outputs(tx,asset::V5::decode(tx),view)
                                                : asset::V6::outputs(tx,asset::V6::decode(tx),view);
   need(tx.vout==expected,"asset output root/value mismatch");
   return true;
  }catch(const asset::Duplicate&){return state.DoS(100,false,REJECT_INVALID,"pq-asset-duplicate-tag");}
  catch(const std::exception& e){return state.DoS(100,false,REJECT_INVALID,"pq-invalid-asset-transition",false,e.what());}
 }
 if(threshold_type(tx)){
  try{
   auto expected = ThresholdV3::handles(tx)
       ? ThresholdV3::outputs(tx,ThresholdV3::decode(tx),view)
       : PackedV4::outputs(tx,PackedV4::decode(tx),view);
   need(tx.vout==expected,"threshold pool output/value/exit mismatch");
   return true;
  }catch(const ThresholdDuplicate&){return state.DoS(100,false,REJECT_INVALID,PackedV4::handles(tx) ? "pq-packed-duplicate-tag" : "pq-threshold-duplicate-tag");}
  catch(const std::exception& e){return state.DoS(100,false,REJECT_INVALID,"pq-invalid-threshold-transition",false,e.what());}
 }
 if(!typed(tx)){for(auto& in:tx.vin)if(marker_any(view.AccessCoin(in.prevout).out.scriptPubKey))return state.DoS(100,false,REJECT_INVALID,"pq-carrier-spend");return true;}
 try{auto t=pc::decode(tx.vExtraPayload);
  need((tx.nType==TRANSACTION_MINT_PQ_OFFLINE)==std::holds_alternative<pq::MintPQ>(t.op),"operation type");
  auto h=host(tx.vin,view);
  // Spending must consume only the carrier; mint consumes actual regular UTXOs.
  if(tx.nType==TRANSACTION_SPEND_PQ_OFFLINE)need(!h.ctx.bootstrap&&tx.vin.size()==1,"spend inputs");
  auto expected=outputs(t,transition(t,h));need(tx.vout==expected,"pool output/value/exit mismatch");
  return true;
 }catch(const std::exception& e){return state.DoS(100,false,REJECT_INVALID,"pq-invalid-transition",false,e.what());}
}
void RegisterRPC(CRPCTable& table){
 static const CRPCCommand cmd[]={
 {"rawtransactions","pqasset6pool",&asset::V6::pool_rpc,true,{}},
 {"rawtransactions","pqasset6bootstrap",&asset::V6::bootstrap_rpc,true,{"bootstrap_bundle_hex","firo_atomic","usdc_atomic","usdt_atomic"}},
 {"rawtransactions","pqasset8raw",&asset::V6::single_raw_rpc,true,{"transfer_frame_hex"}},
 {"rawtransactions","pqasset8claimmessage",&asset::V6::claim_rpc,true,{"fee_txid","note_hex"}},
 {"rawtransactions","pqasset8claimraw",&asset::V6::claim_rpc,true,{"fee_txid","note_hex","signature_base64"}},
 {"rawtransactions","pqasset7raw",&asset::V6::shared_raw_rpc,true,{"transfer_frame_hex"}},
 {"rawtransactions","pqasset6raw",&asset::V6::raw_rpc,true,{"transfer_frame_hex"}},
 {"rawtransactions","pqassetpool",&asset::V5::pool_rpc,true,{}},
 {"rawtransactions","pqassetbootstrap",&asset::V5::bootstrap_rpc,true,{"bootstrap_bundle_hex"}},
 {"rawtransactions","pqassetraw",&asset::V5::raw_rpc,true,{"transfer_frame_hex"}},
 {"rawtransactions","pqthresholdpool",&ThresholdV3::pool_rpc,true,{}},
 {"rawtransactions","pqthresholdintent",&ThresholdV3::intent_rpc,true,{"exit_address","fee_atomic"}},
 {"rawtransactions","pqthresholdmint",&ThresholdV3::mint_rpc,true,{"funding","coin_hex","fee_atomic"}},
 {"rawtransactions","pqthresholdraw",&ThresholdV3::raw_rpc,true,{"exit_address","fee_atomic","proof_hex"}},
 {"rawtransactions","pqthresholdspend",&ThresholdV3::spend_rpc,true,{"exit_address","fee_atomic","proof_hex"}},
 {"rawtransactions","pqpackedpool",&PackedV4::pool_rpc,true,{}},
 {"rawtransactions","pqpackedintent",&PackedV4::intent_rpc,true,{"exit_address","fee_atomic"}},
 {"rawtransactions","pqpackedmint",&PackedV4::mint_rpc,true,{"funding","coin_hex","fee_atomic"}},
 {"rawtransactions","pqpackedraw",&PackedV4::raw_rpc,true,{"exit_address","fee_atomic","proof_hex"}},
 {"rawtransactions","pqpackedspend",&PackedV4::spend_rpc,true,{"exit_address","fee_atomic","proof_hex"}},
 {"rawtransactions","pqverifyjointlab",&pqverifyjointlab,true,{"statement_hex","proof_hex"}},{"rawtransactions","pqcontext",&pqcontext,true,{"outpoints"}},{"rawtransactions","pqcreateraw",&pqcreateraw,true,{"outpoints","payload"}},{"rawtransactions","pqinspect",&pqinspect,true,{"payload"}}
#ifdef SPARKPQ_NATIVE_WALLET
 ,{"wallet","getpqaddress",&getpqaddress,true,{}}
 ,{"wallet","scanpqview",&scanpqview,true,{"address","view_root"}}
 ,{"wallet","getpqviewkey",&getpqviewkey,true,{}}
 ,{"wallet","getpqpool",&getpqpool,true,{}}
 ,{"wallet","listpqcoins",&listpqcoins,true,{}}
 ,{"wallet","getpqbalance",&getpqbalance,true,{}}
 ,{"wallet","mintpq",&mintpq,true,{"funding","recipients","fee_atomic"}}
 ,{"wallet","spendpq",&spendpq,true,{"coin_key","recipients","exits","fee_atomic"}}
#endif
 };
 for(auto& c:cmd)table.appendCommand(c.name,&c);
}
}

