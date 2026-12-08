// Regtest-only shielded FIRO and two fixed test assets. Each transition spends
// the unique carrier UTXO. Its script commits to the complete ordered note
// history, spent nullifiers and remaining FIRO reserve.
namespace asset {
namespace legacy = sparkpq::shielded;
namespace v6 = sparkpq::shielded::v6;
namespace shared = sparkpq::shielded::v7::transfer;
namespace single = sparkpq::shielded::v8::transfer;
namespace old_notes = pq::wallet;
namespace new_notes = v6::wallet;
constexpr CAmount bootstrap_fee = 1000000;
using Amounts = std::array<uint64_t,3>;
constexpr Amounts fixed_issuance{100000000,100000000,80000000};
// PQA03 is authorized only for the v6 bootstrap. PQA01, PQA02 and all
// confirmed state-root encodings keep their historical meanings.
constexpr uint8_t variable_mint_version = 3;
constexpr uint8_t shared_spend_version = 4;
constexpr uint8_t single_spend_version = 5;
constexpr uint8_t claim_version = 6;
constexpr unsigned receipt_vout = 1;

struct TokenFee {
    uint8_t asset;
    uint64_t amount;
};

CScript receipt_script(TokenFee fee) {
    pq::Bytes data{'P','Q','F',1,fee.asset};
    t3number(data,fee.amount,8);
    return CScript()<<data<<OP_DROP<<OP_TRUE;
}

bool is_receipt(const CScript& s) {
    return s.size()==16 && s[0]==13 && s[1]=='P' && s[2]=='Q' && s[3]=='F' &&
           s[4]==1 && (s[5]==1 || s[5]==2) && s[14]==OP_DROP && s[15]==OP_TRUE;
}

struct Receipt {
    TokenFee fee;
    uint256 block;
    CBitcoinAddress payee;
};

bool miner_key(const CScript& reward,CTxDestination& dest) {
    txnouttype type;
    std::vector<std::vector<unsigned char>> solutions;
    return Solver(reward,type,solutions) && (type==TX_PUBKEY || type==TX_PUBKEYHASH) &&
           ExtractDestination(reward,dest);
}

// A claim carries the origin block's coinbase and its Merkle branch. Only the
// RPC constructing the claim reads historical block bodies. Pruned and archival
// validators verify the same proof against the receipt UTXO and indexed header.
constexpr size_t max_coinbase_bytes=65536;
struct RewardProof {
    pq::Bytes coinbase;
    std::vector<uint256> siblings;
};
const CBlockIndex* receipt_origin(const COutPoint& out,const CCoinsViewCache& view) {
    const Coin& coin=view.AccessCoin(out);
    need(out.n==receipt_vout && !coin.IsSpent() && coin.out.nValue==0 &&
         is_receipt(coin.out.scriptPubKey),"missing token fee receipt");
    const auto tip=mapBlockIndex.find(view.GetBestBlock());
    need(tip!=mapBlockIndex.end() && coin.nHeight<=unsigned(tip->second->nHeight),"unconfirmed token fee receipt");
    const auto* origin=tip->second->GetAncestor(coin.nHeight);
    need(origin && origin->nTx>=2,"invalid token fee origin height");
    return origin;
}
RewardProof assemble_reward(const CBlockIndex* origin) {
    CBlock block;
    need(ReadBlockFromDisk(block,origin,Params().GetConsensus()),"RPC requires the token fee origin block");
    CDataStream stream(SER_NETWORK,PROTOCOL_VERSION|SERIALIZE_TRANSACTION_NO_WITNESS);
    stream<<*block.vtx.at(0);
    return {{stream.begin(),stream.end()},BlockMerkleBranch(block,0)};
}
Receipt verified_receipt(const CTxOut& coin,const CBlockIndex* origin,const RewardProof& proof) {
    unsigned levels=0;
    for(unsigned n=origin->nTx;n>1;n=n/2+n%2)++levels;
    need(proof.siblings.size()==levels && proof.coinbase.size()<=max_coinbase_bytes,"token fee reward proof length");
    CDataStream stream(proof.coinbase,SER_NETWORK,PROTOCOL_VERSION|SERIALIZE_TRANSACTION_NO_WITNESS);
    const CTransaction reward(deserialize,stream);
    need(stream.empty() && reward.IsCoinBase() && !reward.vout.empty() &&
         ComputeMerkleRootFromBranch(reward.GetHash(),proof.siblings,0)==origin->hashMerkleRoot,"token fee reward proof");
    CTxDestination dest;
    need(miner_key(reward.vout[0].scriptPubKey,dest),"token fee requires a key-owned miner reward");
    const auto& script=coin.scriptPubKey;
    uint64_t amount=0;
    for(unsigned i=0;i<8;++i)amount|=uint64_t(script[6+i])<<(8*i);
    need(amount>0,"zero token fee receipt");
    return {{script[5],amount},origin->GetBlockHash(),CBitcoinAddress(dest)};
}

std::string claim_message(const COutPoint& carrier,const COutPoint& out,const Receipt& receipt,const pq::Bytes& note) {
    CHashWriter digest(SER_GETHASH,0);
    digest<<Params().GenesisBlock().GetHash()<<carrier<<out<<receipt.block<<receipt.fee.asset<<receipt.fee.amount<<note;
    return "FiroPQ/regtest/token-fee-claim/v1/"+digest.GetHash().GetHex();
}

bool authorized_claim(const CBitcoinAddress& address,const std::string& message,const pq::Bytes& signature) {
    static const auto half_order=ParseHex("7fffffffffffffffffffffffffffffff5d576e7357a4501ddfe92f46681b20a0");
    if(signature.size()!=65 || signature[0]<27 || signature[0]>34 ||
       std::lexicographical_compare(half_order.begin(),half_order.end(),signature.begin()+33,signature.end()))
        return false;
    CHashWriter hash(SER_GETHASH,0);
    hash<<strMessageMagic<<message;
    CKeyID key;
    CPubKey recovered;
    return address.GetKeyID(key) && recovered.RecoverCompact(hash.GetHash(),signature) && recovered.GetID()==key;
}

uint64_t read_rpc_amount(const UniValue& value) {
    need(value.isStr() || value.isNum(),"asset issuance amount must be a positive integer");
    const auto& decimal=value.getValStr();
    need(!decimal.empty() && decimal.front()>='1' && decimal.front()<='9',"asset issuance amount must be a positive integer");
    uint64_t amount{};
    const char* end=decimal.data()+decimal.size();
    const auto parsed=std::from_chars(decimal.data(),end,amount);
    need(parsed.ec==std::errc{} && parsed.ptr==end,"asset issuance amount out of range or malformed");
    return amount;
}
constexpr size_t max_notes = 63;
constexpr size_t max_payload = 990000; // Below one full regtest block including its coinbase.
struct Duplicate : std::exception {};

struct LegacyWire {
    using Note = th::FundedCoin;
    using Transfer = legacy::transfer::Transfer;
    using Context = legacy::transfer::Context;
    using Tag = std::array<uint8_t,64>;
    static constexpr int mint = TRANSACTION_MINT_PQ_ASSET, spend = TRANSACTION_SPEND_PQ_ASSET;
    static constexpr uint8_t version = 5, payload_version = 1;
    static constexpr int bootstrap_height = 4;
    static constexpr std::string_view domain = "FiroPQ/shielded-three-asset/state/v1";
    static constexpr auto note_size = old_notes::shielded_note_bytes;
    static constexpr auto encode_note = old_notes::encode_shielded_note;
    static constexpr auto decode_note = old_notes::decode_shielded_note;
    static constexpr auto setup = old_notes::shielded_wallet_domain;
    static Transfer decode_spend(int, const pq::Bytes& bytes) {
        return legacy::transfer::decode(bytes);
    }
    static constexpr auto verify = legacy::transfer::verify;
    static Tag pack(const pq::Coeffs& c) {
        Tag tag{};need(c.size()==tag.size(),"asset nullifier width");
        for(size_t i=0;i<c.size();++i) {
            need(c[i]<=255,"asset nullifier octet");
            tag[i]=static_cast<uint8_t>(c[i]);
        }
        return tag;
    }
    static bool valid_issuance(const Note& note,size_t asset,uint64_t amount) {
        const auto expected=legacy::values::commit(legacy::values::Opening{uint8_t(asset),amount,{}});
        const auto& commitment=note.coin.commitment;
        if(expected.size()!=2*commitment.size()) return false;
        for(size_t j=0;j<commitment.size();++j)
            if(commitment[j]!=uint16_t(expected[2*j]|(uint16_t(expected[2*j+1])<<8)))return false;
        return true;
    }
};

struct DiversifiedWire {
    using Note = v6::FundedCoin;
    using Transfer = std::variant<v6::transfer::Transfer,shared::Transfer,single::Transfer>;
    using Context = v6::transfer::Context;
    using Tag = v6::member::PackedTag;
    static constexpr int mint = TRANSACTION_MINT_PQ_ASSET_V6, spend = TRANSACTION_SPEND_PQ_ASSET_V6;
    static constexpr uint8_t version = 6, payload_version = 2;
    static constexpr int bootstrap_height = 5;
    static constexpr std::string_view domain = "FiroPQ/shielded-three-asset/state/v2";
    static constexpr auto note_size = new_notes::shielded_note_bytes;
    static constexpr auto encode_note = new_notes::encode_shielded_note;
    static constexpr auto decode_note = new_notes::decode_shielded_note;
    static constexpr auto setup = new_notes::shielded_wallet_domain;
    static Transfer decode_spend(int type,const pq::Bytes& bytes) {
        if(type==TRANSACTION_SPEND_PQ_ASSET_SINGLE)return single::decode(bytes);
        if(type==TRANSACTION_SPEND_PQ_ASSET_SHARED)return shared::decode(bytes);
        need(type==spend,"asset spend type");
        return v6::transfer::decode(bytes);
    }
    static bool verify(const pq::OfflineSuite& suite,const Context& ctx,
                       const std::vector<Note>& ledger,const Transfer& tx) {
        if(const auto* tx6=std::get_if<v6::transfer::Transfer>(&tx))
            return v6::transfer::verify(suite,ctx,ledger,*tx6);
        if(const auto* tx7=std::get_if<shared::Transfer>(&tx))
            return shared::verify(suite,ctx,ledger,*tx7);
        return single::verify(suite,ctx,ledger,std::get<single::Transfer>(tx));
    }
    static constexpr auto pack = v6::member::pack_tag;
    static bool valid_issuance(const Note& note,size_t asset,uint64_t amount) {
        return new_notes::verify_bootstrap_note(chain(),note,uint8_t(asset),amount);
    }
};

template<class Wire>
struct Pool {
    using Note = typename Wire::Note;
    using Transfer = typename Wire::Transfer;
    using Tag = typename Wire::Tag;
    struct Genesis {
        Amounts amounts;
        std::array<Note,3> notes;
    };
    struct Claim {
        Note note;
        pq::Bytes signature;
        RewardProof proof;
    };
    struct State {
        CAmount reserve{};
        std::vector<Note> ledger;
        std::set<Tag> spent;
        std::set<uint256> pending;
        bool pending_here{};
        size_t pending_count() const { return pending.size()+(pending_here?1u:0u); }
    };
    struct Operation {
        State before;
        std::variant<Genesis,Transfer,Claim> body;
    };
    static bool handles(const CTransaction& tx) {
        return tx.nType==Wire::mint || tx.nType==Wire::spend ||
               (Wire::version==6 && (tx.nType==TRANSACTION_SPEND_PQ_ASSET_SHARED ||
                tx.nType==TRANSACTION_SPEND_PQ_ASSET_SINGLE || tx.nType==TRANSACTION_CLAIM_PQ_TOKEN_FEE));
    }
    static bool marker_matches(const CScript& s) { return marker_any(s) && s[4]==Wire::version; }
    static pq::Bytes take(ThresholdReader& r,size_t count) {
        need(count<=r.bytes.size()-r.pos,"short asset field");
        const auto first=r.bytes.begin()+r.pos;
        r.pos+=count;return {first,first+count};
    }
    static Genesis read_genesis(ThresholdReader& r,bool explicit_amounts) {
        Genesis g{fixed_issuance,{}};
        if(explicit_amounts) {
            for(auto& amount:g.amounts){
                amount=r.number(8);
                need(amount>0,"asset issuance amount must be positive");
            }
            need(g.amounts[0]<=uint64_t(MAX_MONEY),"asset native issuance amount out of range");
        }
        for(auto& note:g.notes)note=Wire::decode_note(take(r,Wire::note_size));
        return g;
    }
    static pq::Bytes encode_state(const State& state) {
        need(MoneyRange(state.reserve) && state.ledger.size()+state.pending_count()<=max_notes &&
             state.spent.size()<=state.ledger.size(),"asset state dimensions");
        pq::Bytes bytes;
        bytes.reserve(10+state.ledger.size()*Wire::note_size+state.spent.size()*std::tuple_size_v<Tag>);
        t3number(bytes,state.reserve,8);
        // Existing encodings are identical until the first outstanding token
        // receipt. Each receipt reserves space for precisely one future note.
        bytes.push_back(uint8_t(state.ledger.size())|(state.pending_count()?0x80:0));
        if(state.pending_count()) {
            bytes.push_back(uint8_t(state.pending.size())|(state.pending_here?0x80:0));
            for(const auto& id:state.pending)bytes.insert(bytes.end(),id.begin(),id.end());
        }
        for(const auto& entry:state.ledger) {
            const auto record=Wire::encode_note(entry);
            bytes.insert(bytes.end(),record.begin(),record.end());
        }
        bytes.push_back(uint8_t(state.spent.size()));
        for(const auto& tag:state.spent)bytes.insert(bytes.end(),tag.begin(),tag.end());
        return bytes;
    }
    static State read_state(ThresholdReader& r) {
        State state;
        const uint64_t value=r.number(8);
        need(value<=uint64_t(MAX_MONEY),"asset reserve");
        state.reserve=CAmount(value);
        const auto field=r.number(1);
        const auto count=field&0x7f;
        if(field&0x80) {
            const auto flags=r.number(1);
            const auto known=flags&0x7f;
            state.pending_here=(flags&0x80)!=0;
            need(Wire::version==6 && flags!=0 && count+known+state.pending_here<=max_notes,"asset pending claim encoding");
            for(size_t i=0;i<known;++i) {
                const uint256 id(take(r,32));
                need(state.pending.empty() || *state.pending.rbegin()<id,"token fee reservation order");
                state.pending.insert(id);
            }
        }
        need(count+state.pending_count()<=max_notes,"asset ledger bound");
        state.ledger.reserve(count);
        for(size_t i=0;i<count;++i)state.ledger.push_back(Wire::decode_note(take(r,Wire::note_size)));
        const auto spent=r.number(1);need(spent<=count,"asset nullifier count");
        for(size_t i=0;i<spent;++i) {
            Tag tag{};const auto bytes=take(r,tag.size());
            std::copy(bytes.begin(),bytes.end(),tag.begin());
            if constexpr (Wire::version==6) (void)v6::member::unpack_tag(tag);
            need(state.spent.empty() || *state.spent.rbegin()<tag,"asset nullifier order");
            state.spent.insert(tag);
        }
        return state;
    }
    static pq::Seed root(const State& state) {
        constexpr std::string_view domain=Wire::domain;
        const auto network=chain();const auto bytes=encode_state(state);pq::Seed digest{};
        CSHA256().Write(reinterpret_cast<const uint8_t*>(domain.data()),domain.size())
            .Write(network.data(),network.size()).Write(bytes.data(),bytes.size()).Finalize(digest.data());
        return digest;
    }
    static CScript script(const State& state) {
        const auto digest=root(state);pq::Bytes p{'P','Q','C',Wire::version};
        p.insert(p.end(),digest.begin(),digest.end());return CScript()<<p<<OP_DROP<<OP_TRUE;
    }
    static pq::Seed prevout_id(const COutPoint& out) { return pq::funding_id(chain(),seed(out.hash),out.n); }
    static Operation decode(const CTransaction& tx) {
        const auto& bytes=tx.vExtraPayload;
        need(handles(tx) && bytes.size()>=4 && bytes.size()<=max_payload &&
             bytes[0]=='P' && bytes[1]=='Q' && bytes[2]=='A',"asset payload");
        const bool variable=Wire::version==6 && tx.nType==Wire::mint && bytes[3]==variable_mint_version;
        uint8_t expected=Wire::payload_version;
        if(tx.nType==TRANSACTION_SPEND_PQ_ASSET_SHARED)expected=shared_spend_version;
        if(tx.nType==TRANSACTION_SPEND_PQ_ASSET_SINGLE)expected=single_spend_version;
        if(tx.nType==TRANSACTION_CLAIM_PQ_TOKEN_FEE)expected=claim_version;
        need(bytes[3]==expected || variable,"asset payload version");
        ThresholdReader r{bytes,4};
        Operation t;t.before=read_state(r);
        if(tx.nType==Wire::mint)t.body=read_genesis(r,variable);
        else if(tx.nType==TRANSACTION_CLAIM_PQ_TOKEN_FEE) {
            Claim claim{Wire::decode_note(take(r,Wire::note_size)),take(r,65),{r.field(max_coinbase_bytes),{}}};
            const auto count=r.number(1);need(count<=32,"token fee reward path depth");
            for(size_t i=0;i<count;++i) {
                const auto hash=take(r,32);
                claim.proof.siblings.emplace_back(hash);
            }
            t.body=std::move(claim);
        }
        else t.body=Wire::decode_spend(tx.nType,take(r,bytes.size()-r.pos));
        need(r.pos==bytes.size(),"trailing asset bytes");
        return t;
    }
    static pq::Bytes payload(const State& before,const pq::Bytes& body,uint8_t version=Wire::payload_version) {
        pq::Bytes bytes{'P','Q','A',version};
        const auto state=encode_state(before);
        need(bytes.size()+state.size()+body.size()<=max_payload,"asset transaction size");
        bytes.insert(bytes.end(),state.begin(),state.end());
        bytes.insert(bytes.end(),body.begin(),body.end());return bytes;
    }
    static void append(State& state,const Note& note) {
        need(state.ledger.size()+state.pending_count()<max_notes,"asset ledger capacity");
        for(const auto& existing:state.ledger)need(existing.coin.key!=note.coin.key,"duplicate asset owner key");
        state.ledger.push_back(note);
    }
    static void issue(State& state,const Genesis& genesis) {
        need(state.reserve==0 && state.ledger.empty() && state.spent.empty() && !state.pending_count(),"asset genesis prior");
        for(size_t i=0;i<genesis.notes.size();++i) {
            need(Wire::valid_issuance(genesis.notes[i],i,genesis.amounts[i]),"asset issuance commitment");
            append(state,genesis.notes[i]);
        }
        state.reserve=CAmount(genesis.amounts[0]);
    }
    template<class Spend>
    static void apply_spend(State& state,const Spend& tx,bool check_spent) {
        uint64_t native_fee=tx.fee;
        if constexpr (std::is_same_v<Spend,single::Transfer>) {
            need(tx.fee_asset<3 && tx.fee>0,"asset fee identifier/amount");
            if(tx.fee_asset!=0) {
                native_fee=0;
                state.pending_here=true;
            }
        }
        need(native_fee<=uint64_t(state.reserve),"asset fee exceeds reserve");
        for(const auto& nullifier:tx.nullifiers) {
            const auto inserted=state.spent.insert(Wire::pack(nullifier)).second;
            if(check_spent && !inserted)throw Duplicate();
        }
        for(const auto& output:tx.outputs)append(state,output);
        state.reserve-=CAmount(native_fee);
    }
    // The output cannot contain its own txid. On the next transition the
    // authenticated carrier prevout identifies that payment and its vout[1].
    static void resolve_receipt(State& state,const uint256& carrier) {
        if(state.pending_here) {
            need(state.pending.insert(carrier).second,"duplicate token fee reservation");
            state.pending_here=false;
        }
    }
    static void collect(State& state,const uint256& carrier,const uint256& fee_id,const Note& note) {
        resolve_receipt(state,carrier);
        need(state.pending.erase(fee_id)==1,"unreserved token fee receipt");
        append(state,note);
    }
    static void apply(State& state,const uint256& carrier,const Transfer& tx,bool check_spent) {
        resolve_receipt(state,carrier);
        if constexpr (Wire::version==6)
            std::visit([&](const auto& spend){ apply_spend(state,spend,check_spent); },tx);
        else
            apply_spend(state,tx,check_spent);
    }
    static std::vector<CTxOut> spend_outputs(State& state,const uint256& carrier,const Transfer& tx,bool check_spent) {
        apply(state,carrier,tx,check_spent);
        std::vector<CTxOut> out{CTxOut(state.reserve,script(state))};
        if constexpr (Wire::version==6) {
            const auto* payment=std::get_if<single::Transfer>(&tx);
            if(payment && payment->fee_asset!=0)
                out.emplace_back(0,receipt_script({payment->fee_asset,payment->fee}));
        }
        return out;
    }
    static std::vector<CTxOut> outputs(const CTransaction& tx,Operation op,const CCoinsViewCache& view) {
        const bool claim=tx.nType==TRANSACTION_CLAIM_PQ_TOKEN_FEE;
        need(tx.nLockTime==0 && tx.vin.size()==(claim?2u:1u),"asset input/locktime");
        for(const auto& in:tx.vin)need(in.nSequence==CTxIn::SEQUENCE_FINAL,"asset input sequence");
        const auto& input=tx.vin[0];const auto& source=view.AccessCoin(input.prevout);
        need(!source.IsSpent() && MoneyRange(source.out.nValue),"missing asset funding");
        if(auto genesis=std::get_if<Genesis>(&op.body)) {
            need(source.IsCoinBase() && source.nHeight==Wire::bootstrap_height && input.prevout.n==0 &&
                 !source.out.scriptPubKey.IsUnspendable() && !marker_any(source.out.scriptPubKey),"asset singleton bootstrap outpoint");
            need(source.out.nValue>=bootstrap_fee &&
                 genesis->amounts[0]<=uint64_t(source.out.nValue-bootstrap_fee),"asset bootstrap reserve");
            issue(op.before,*genesis);
            std::vector<CTxOut> out{CTxOut(op.before.reserve,script(op.before))};
            const auto change=source.out.nValue-op.before.reserve-bootstrap_fee;
            if(change>0)out.emplace_back(change,source.out.scriptPubKey);
            return out;
        }
        need(marker_matches(source.out.scriptPubKey) && source.out.nValue==op.before.reserve &&
             source.out.scriptPubKey==script(op.before) && !op.before.ledger.empty(),"asset previous root/reserve");
        need(input.scriptSig.empty() && input.scriptWitness.IsNull(),"asset carrier unlocking data");
        if(const auto* collection=std::get_if<Claim>(&op.body)) {
            const auto& fee_input=tx.vin[1];
            need(fee_input.scriptSig.empty() && fee_input.scriptWitness.IsNull(),"token fee unlocking data");
            const auto* origin=receipt_origin(fee_input.prevout,view);
            const Receipt receipt=verified_receipt(view.AccessCoin(fee_input.prevout).out,origin,collection->proof);
            const auto message=claim_message(input.prevout,fee_input.prevout,receipt,Wire::encode_note(collection->note));
            need(authorized_claim(receipt.payee,message,collection->signature),"token fee miner signature");
            need(Wire::valid_issuance(collection->note,receipt.fee.asset,receipt.fee.amount),"token fee note commitment");
            collect(op.before,input.prevout.hash,fee_input.prevout.hash,collection->note);
            return {CTxOut(op.before.reserve,script(op.before))};
        }
        const auto& transfer=std::get<Transfer>(op.body);
        const typename Wire::Context ctx{chain(),root(op.before),prevout_id(input.prevout)};
        static const pq::OfflineSuite suite(Wire::setup(chain()));
        need(Wire::verify(suite,ctx,op.before.ledger,transfer),"asset transfer proof rejected");
        return spend_outputs(op.before,input.prevout.hash,transfer,true);
    }
    struct Confirmed { State state; std::optional<COutPoint> carrier; };
    static Confirmed current() {
        AssertLockHeld(cs_main);
        for(int h=chainActive.Height();h>=Wire::bootstrap_height;--h) {
            CBlock block;need(ReadBlockFromDisk(block,chainActive[h],Params().GetConsensus()),"read active asset block");
            for(auto iter=block.vtx.rbegin();iter!=block.vtx.rend();++iter) {
                const auto& tx=**iter;if(!handles(tx))continue;
                auto op=decode(tx);
                if(auto genesis=std::get_if<Genesis>(&op.body))issue(op.before,*genesis);
                else if(auto claim=std::get_if<Claim>(&op.body))collect(op.before,tx.vin[0].prevout.hash,tx.vin[1].prevout.hash,claim->note);
                else apply(op.before,tx.vin[0].prevout.hash,std::get<Transfer>(op.body),true);
                const COutPoint out(tx.GetHash(),0);const auto& coin=pcoinsTip->AccessCoin(out);
                need(!coin.IsSpent() && coin.out.nValue==op.before.reserve && coin.out.scriptPubKey==script(op.before),"asset carrier history");
                return {std::move(op.before),out};
            }
        }
        return {};
    }
    static void require_rpc(const JSONRPCRequest& r,size_t argc,const std::string& usage) {
        if(r.fHelp || r.params.size()!=argc)throw std::runtime_error(r.strMethod+usage);
        if(!enabled())throw JSONRPCError(RPC_INVALID_REQUEST,"shielded asset pool requires regtest");
    }
    static UniValue pool_rpc(const JSONRPCRequest& r) {
        require_rpc(r,0," (confirmed shielded regtest notes and spent nullifiers)");
        try {
            LOCK(cs_main);const auto live=current();
            UniValue o(UniValue::VOBJ),records(UniValue::VARR),tags(UniValue::VARR);
            for(const auto& entry:live.state.ledger)records.push_back(HexStr(Wire::encode_note(entry)));
            for(const auto& tag:live.state.spent)tags.push_back(HexStr(tag));
            o.pushKV("chain",HexStr(chain()));o.pushKV("root",HexStr(root(live.state)));
            o.pushKV("notes",records);o.pushKV("tags",tags);o.pushKV("pool_atomic",int64_t(live.state.reserve));
            if constexpr (Wire::version==6)o.pushKV("pending_token_claims",int(live.state.pending_count()));
            if(live.carrier) {
                o.pushKV("txid",live.carrier->hash.GetHex());o.pushKV("vout",int(live.carrier->n));
                o.pushKV("prevout_id",HexStr(prevout_id(*live.carrier)));
            }
            return o;
        } catch(const std::exception& e){throw JSONRPCError(RPC_MISC_ERROR,e.what());}
    }
    static UniValue bootstrap_rpc(const JSONRPCRequest& r) {
        const bool variable=Wire::version==6 && r.params.size()==4;
        require_rpc(r,variable?4:1,Wire::version==6
            ? " bootstrap_bundle_hex [firo_atomic usdc_atomic usdt_atomic] (three positive integer amounts in base units)"
            : " bootstrap_bundle_hex (three ordered genesis notes)");
        try {
            need(r.params[0].isStr() && r.params[0].get_str().size()==6*Wire::note_size,"asset bootstrap bundle size");
            const auto records=ParseHexV(r.params[0],"bootstrap bundle");
            pq::Bytes body;
            if(variable)for(size_t i=1;i<=3;++i)t3number(body,read_rpc_amount(r.params[i]),8);
            body.insert(body.end(),records.begin(),records.end());
            CMutableTransaction tx;tx.nVersion=3;tx.nType=Wire::mint;
            {
                LOCK(cs_main);need(chainActive.Height()>=Wire::bootstrap_height,"missing asset funding block");
                CBlock block;need(ReadBlockFromDisk(block,chainActive[Wire::bootstrap_height],Params().GetConsensus()),"read asset funding block");
                tx.vin.emplace_back(COutPoint(block.vtx.at(0)->GetHash(),0));
                tx.vExtraPayload=payload(State{},body,variable?variable_mint_version:Wire::payload_version);
                CTransaction draft(tx);tx.vout=outputs(draft,decode(draft),*pcoinsTip);
            }
            return t3submit(r,tx,true);
        } catch(const std::exception& e){throw JSONRPCError(RPC_INVALID_PARAMETER,e.what());}
    }
    static UniValue raw_rpc(const JSONRPCRequest& r) {return raw(r,Wire::spend,Wire::payload_version);}
    static UniValue single_raw_rpc(const JSONRPCRequest& r) {
        static_assert(Wire::version==6);
        return raw(r,TRANSACTION_SPEND_PQ_ASSET_SINGLE,single_spend_version);
    }
    static UniValue claim_rpc(const JSONRPCRequest& r) {
        static_assert(Wire::version==6);
        const bool sign=r.strMethod=="pqasset8claimmessage";
        require_rpc(r,sign?2:3,sign?" fee_txid note_hex":" fee_txid note_hex signature_base64");
        try {
            const COutPoint fee_out(ParseHashV(r.params[0],"fee_txid"),receipt_vout);
            need(r.params[1].isStr() && r.params[1].get_str().size()==Wire::note_size*2,"token fee note size");
            const auto bytes=ParseHexV(r.params[1],"note_hex");
            const Note note=Wire::decode_note(bytes);
            LOCK(cs_main);
            auto live=current();need(bool(live.carrier),"asset pool empty");
            need(live.state.pending.count(fee_out.hash) ||
                 (live.state.pending_here && fee_out.hash==live.carrier->hash),"unreserved token fee receipt");
            const auto* origin=receipt_origin(fee_out,*pcoinsTip);
            const auto proof=assemble_reward(origin);
            const auto receipt=verified_receipt(pcoinsTip->AccessCoin(fee_out).out,origin,proof);
            if(sign) {
                UniValue result(UniValue::VOBJ);
                result.pushKV("address",receipt.payee.ToString());
                result.pushKV("message",claim_message(*live.carrier,fee_out,receipt,bytes));
                result.pushKV("fee_asset",int(receipt.fee.asset));
                result.pushKV("fee_atomic",std::to_string(receipt.fee.amount));
                result.pushKV("reward_block",receipt.block.GetHex());
                result.pushKV("receipt_vout",int(receipt_vout));
                return result;
            }
            bool invalid=false;
            const auto signature=DecodeBase64(r.params[2].get_str().c_str(),&invalid);
            need(!invalid && signature.size()==65,"token fee signature must be 65 bytes");
            auto body=bytes;body.insert(body.end(),signature.begin(),signature.end());
            t3field(body,proof.coinbase);body.push_back(uint8_t(proof.siblings.size()));
            for(const auto& sibling:proof.siblings)body.insert(body.end(),sibling.begin(),sibling.end());
            CMutableTransaction tx;tx.nVersion=3;tx.nType=TRANSACTION_CLAIM_PQ_TOKEN_FEE;
            tx.vin.emplace_back(*live.carrier);tx.vin.emplace_back(fee_out);
            tx.vExtraPayload=payload(live.state,body,claim_version);
            collect(live.state,live.carrier->hash,fee_out.hash,note);
            tx.vout.emplace_back(live.state.reserve,script(live.state));
            return EncodeHexTx(CTransaction(tx));
        } catch(const std::exception& e) {throw JSONRPCError(RPC_INVALID_PARAMETER,e.what());}
    }
    static UniValue shared_raw_rpc(const JSONRPCRequest& r) {
        static_assert(Wire::version==6);
        return raw(r,TRANSACTION_SPEND_PQ_ASSET_SHARED,shared_spend_version);
    }
    static UniValue raw(const JSONRPCRequest& r,int type,uint8_t version) {
        require_rpc(r,1," transfer_frame_hex (construct a shielded asset carrier transaction)");
        try {
            need(r.params[0].isStr() && r.params[0].get_str().size()<=2*max_payload,"asset frame size");
            const auto frame=ParseHexV(r.params[0],"asset frame");const auto transfer=Wire::decode_spend(type,frame);
            LOCK(cs_main);auto live=current();need(bool(live.carrier),"asset pool empty");
            CMutableTransaction tx;tx.nVersion=3;tx.nType=type;
            tx.vin.emplace_back(*live.carrier);tx.vExtraPayload=payload(live.state,frame,version);
            tx.vout=spend_outputs(live.state,live.carrier->hash,transfer,false);
            return EncodeHexTx(CTransaction(tx));
        } catch(const std::exception& e){throw JSONRPCError(RPC_INVALID_PARAMETER,e.what());}
    }
};
using V5 = Pool<LegacyWire>;
using V6 = Pool<DiversifiedWire>;
bool handles(const CTransaction& tx) { return V5::handles(tx) || V6::handles(tx); }
} // namespace asset
