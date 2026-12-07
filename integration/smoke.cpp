// Isolated host-boundary smoke test; no consensus or wallet changes.
#include "uint256.h"
#include <sparkpq/research.hpp>
#include <algorithm>
#include <iostream>

int main() {
    using namespace sparkpq;
    uint256 block;
    for (unsigned i = 0; i < block.size(); ++i) block.begin()[i] = static_cast<Byte>(i + 1);
    Id anchor{};
    std::copy(block.begin(), block.end(), anchor.begin());
    uint256 roundtrip;
    std::copy(anchor.begin(), anchor.end(), roundtrip.begin());
    if (block != roundtrip || anchor.front() != 1 || anchor.back() != 32) return 1;
    Id profile{}, chain{}; profile[0] = 1; chain[0] = 2;
    const Engine engine({profile,1,1,1,2,4096,4096},chain);
    const Bytes keys{0,1};
    const Signature signature{profile,chain,{1},{2}};
    const auto result = engine.verify({keys},Bytes{3},signature);
    if (result.status != Status::BackendUnavailable || result.tag) return 2;
    research::Ledger ledger(engine,{research::Network::Mainnet,true,0},{},{},{},anchor);
    Id next{}; next[0] = 9;
    if (ledger.connect({next,anchor,1,{}}) != research::Result::Disabled) return 3;
    std::cout << "PASS Firo uint256 byte mapping and fail-closed research boundary\n";
    return 0;
}
