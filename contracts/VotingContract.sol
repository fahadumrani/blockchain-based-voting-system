// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

/// @title Blockchain-Based Voting System (Sepolia) - commit-reveal voting.
/// @notice Final-year project system. Commit-reveal hides
///         the selection only during the voting phase. After reveal, the
///         selection and wallet are public on the chain. This is NOT a
///         production-grade election system. Review carefully before any real
///         use. No CNIC, name, phone or password is ever stored on-chain.
contract VotingContract {
    enum Phase { Setup, Voting, Reveal, Closed }
    uint8 public constant NA = 0;
    uint8 public constant PA = 1;

    address public owner;

    // ---------------- Per-election state ----------------
    struct Candidate {
        uint256 id;
        string  name;        // off-chain identities are NOT stored for votes
        string  photoRef;    // off-chain image reference only
        string  party;
        string  symbol;
        string  constituency;
        uint8   assemblyType;   // NA or PA
        bool    active;
    }

    struct Election {
        bool    initialized;
        string  title;
        Phase   phase;
        uint256[] candidateIds;
        mapping(uint256 => bool) candidateExists;
        mapping(uint256 => Candidate) candidates;
        // voter wallet -> ballot -> commitment hash
        mapping(address => mapping(uint8 => bytes32)) commitments;
        // voter wallet -> ballot -> revealed?
        mapping(address => mapping(uint8 => bool)) voted;
        mapping(uint256 => uint256) candidateVotes;   // authoritative tally
        uint256 totalVotes;                           // valid revealed votes
    }

    mapping(uint256 => Election) private _elections;
    uint256 public lastElectionId;   // the single active/current election

    // ---------------- Per-voter registration ----------------
    mapping(address => bool) public isRegistered;
    mapping(address => mapping(uint8 => bool)) public eligibleBallot;
    // voter => ballot => constituency: NA and PA halqas are stored
    // separately, so a PA reveal is checked against the voter's PA
    // halqa, never against the NA halqa.
    mapping(address => mapping(uint8 => string)) public voterConstituency;
    // voter => keyed (HMAC) CNIC hash recorded at registration
    mapping(address => bytes32) public voterCnicHash;
    // NOTE: there is deliberately NO one-wallet-per-cnicHash binding.
    // registerVoter is owner-only, and a citizen whose wallet is lost
    // must be registerable under a replacement wallet with the same
    // hash - a binding guard reverted exactly that flow (it broke
    // tests/test_sepolia.py in the audit-5 battery), while adding no
    // protection against outsiders, who cannot call this function.

    event ElectionCreated(uint256 indexed electionId, string title);
    event CandidateAdded(uint256 indexed electionId, uint256 indexed candidateId, string name);
    event CandidateEdited(uint256 indexed electionId, uint256 indexed candidateId);
    event CandidateRemoved(uint256 indexed electionId, uint256 indexed candidateId);
    event VoterRegistered(address indexed voter, bool naEligible,
                          bool paEligible, bytes32 cnicHash);
    event PhaseChanged(uint256 indexed electionId, Phase phase);
    event Commitment(uint256 indexed electionId, address indexed voter, uint8 ballot, bytes32 commitment);
    event Revealed(uint256 indexed electionId, address indexed voter, uint8 ballot, uint256 candidateId);
    event OwnershipTransferred(address indexed previousOwner, address indexed newOwner);

    modifier onlyOwner() { require(msg.sender == owner, "not owner"); _; }

    constructor() { owner = msg.sender; }

    function transferOwnership(address newOwner) external onlyOwner {
        require(newOwner != address(0), "zero address");
        address previousOwner = owner;
        owner = newOwner;
        emit OwnershipTransferred(previousOwner, newOwner);
    }

    // ---------------- Election lifecycle ----------------
    function createElection(uint256 electionId, string calldata title) external onlyOwner {
        require(!_elections[electionId].initialized, "election exists");
        require(bytes(title).length > 0, "empty title");
        // New election allowed only after the previous one is Closed.
        if (lastElectionId != 0) {
            require(_elections[lastElectionId].phase == Phase.Closed,
                    "previous election not closed");
        }
        lastElectionId = electionId;
        _elections[electionId].initialized = true;
        _elections[electionId].title = title;
        _elections[electionId].phase = Phase.Setup;
        emit ElectionCreated(electionId, title);
    }

    function getPhase(uint256 electionId) public view returns (Phase) {
        return _elections[electionId].phase;
    }

    function getTitle(uint256 electionId) public view returns (string memory) {
        return _elections[electionId].title;
    }

    function setPhase(uint256 electionId, Phase newPhase) external onlyOwner {
        Election storage e = _elections[electionId];
        require(e.initialized, "no such election");
        require(electionId == lastElectionId, "not current election");
        Phase current = e.phase;
        require(newPhase >= Phase.Setup && newPhase <= Phase.Closed, "bad phase");
        // Only permitted: Setup->Voting, Voting->Reveal, Reveal->Closed.
        if (current == Phase.Setup)       { require(newPhase == Phase.Voting,  "Setup->Voting only"); }
        else if (current == Phase.Voting) { require(newPhase == Phase.Reveal,  "Voting->Reveal only"); }
        else if (current == Phase.Reveal) { require(newPhase == Phase.Closed,  "Reveal->Closed only"); }
        else { revert("already closed"); }
        if (newPhase == Phase.Voting) {
            require(e.candidateIds.length > 0, "no candidates");
        }
        e.phase = newPhase;
        emit PhaseChanged(electionId, newPhase);
    }

    // ---------------- Candidate management (Setup only; contract-enforced) ----------------
    function addCandidate(
        uint256 electionId, uint256 candidateId, string calldata name,
        string calldata photoRef, string calldata party, string calldata symbol,
        string calldata constituency, uint8 assemblyType
    ) external onlyOwner {
        Election storage e = _elections[electionId];
        require(e.initialized, "no such election");
        require(e.phase == Phase.Setup, "candidates locked");
        require(assemblyType == NA || assemblyType == PA, "bad assembly type");
        require(!e.candidateExists[candidateId], "candidate id used");
        e.candidateExists[candidateId] = true;
        e.candidateIds.push(candidateId);
        e.candidates[candidateId] = Candidate({
            id: candidateId, name: name, photoRef: photoRef, party: party,
            symbol: symbol, constituency: constituency,
            assemblyType: assemblyType, active: true
        });
        emit CandidateAdded(electionId, candidateId, name);
    }

    function editCandidate(
        uint256 electionId, uint256 candidateId, string calldata name,
        string calldata photoRef, string calldata party, string calldata symbol,
        string calldata constituency, uint8 assemblyType
    ) external onlyOwner {
        Election storage e = _elections[electionId];
        require(e.initialized && e.candidateExists[candidateId], "no candidate");
        require(e.phase == Phase.Setup, "candidates locked");
        require(assemblyType == NA || assemblyType == PA, "bad assembly type");
        Candidate storage c = e.candidates[candidateId];
        c.name = name; c.photoRef = photoRef; c.party = party; c.symbol = symbol;
        c.constituency = constituency; c.assemblyType = assemblyType;
        emit CandidateEdited(electionId, candidateId);
    }

    function removeCandidate(uint256 electionId, uint256 candidateId) external onlyOwner {
        Election storage e = _elections[electionId];
        require(e.initialized && e.candidateExists[candidateId], "no candidate");
        require(e.phase == Phase.Setup, "candidates locked");
        uint256[] storage ids = e.candidateIds;
        for (uint256 i = 0; i < ids.length; i++) {
            if (ids[i] == candidateId) {
                ids[i] = ids[ids.length - 1];
                ids.pop();
                break;
            }
        }
        e.candidates[candidateId].active = false;
        emit CandidateRemoved(electionId, candidateId);
    }

    function getCandidateCount(uint256 electionId) public view returns (uint256) {
        return _elections[electionId].candidateIds.length;
    }

    function getCandidateId(uint256 electionId, uint256 idx) public view returns (uint256) {
        return _elections[electionId].candidateIds[idx];
    }

    function getCandidate(uint256 electionId, uint256 candidateId)
        public view
        returns (uint256 id, string memory name, string memory photoRef,
                 string memory party, string memory symbol,
                 string memory constituency, uint8 assemblyType, bool active)
    {
        Candidate storage c = _elections[electionId].candidates[candidateId];
        return (c.id, c.name, c.photoRef, c.party, c.symbol,
                c.constituency, c.assemblyType, c.active);
    }

    // ---------------- Voter registration (owner-authorized) ----------------
    function registerVoter(address voter, string calldata naConstituency,
                           string calldata paConstituency,
                           bool naEligible, bool paEligible,
                           bytes32 cnicHash) external onlyOwner {
        require(_elections[lastElectionId].phase == Phase.Setup,
                "voters lock after setup");
        require(naEligible || paEligible, "no ballot eligibility");
        if (naEligible) {
            require(bytes(naConstituency).length > 0,
                    "NA constituency required");
        }
        if (paEligible) {
            require(bytes(paConstituency).length > 0,
                    "PA constituency required");
        }
        isRegistered[voter] = true;
        voterConstituency[voter][NA] = naConstituency;
        voterConstituency[voter][PA] = paConstituency;
        voterCnicHash[voter] = cnicHash;
        eligibleBallot[voter][NA] = naEligible;
        eligibleBallot[voter][PA] = paEligible;
        emit VoterRegistered(voter, naEligible, paEligible, cnicHash);
    }

    /// @notice The constituency a voter is registered with for one
    /// ballot (0 = NA, 1 = PA).
    function voterConstituencyOf(address voter, uint8 ballot)
        public view returns (string memory)
    {
        return voterConstituency[voter][ballot];
    }

    function isEligible(address voter, uint8 ballot) public view returns (bool) {
        return isRegistered[voter] && eligibleBallot[voter][ballot];
    }

    // ---------------- Commit phase ----------------
    function hashCommitment(uint256 electionId, uint8 ballot, uint256 candidateId,
                            bytes32 nonce, address voter)
        public pure returns (bytes32)
    {
        return keccak256(abi.encode(electionId, ballot, candidateId, nonce, voter));
    }

    function commitVote(uint256 electionId, uint8 ballot, bytes32 commitment) external {
        require(electionId == lastElectionId, "not current election");
        Election storage e = _elections[electionId];
        require(e.phase == Phase.Voting, "not voting phase");
        require(ballot == NA || ballot == PA, "bad ballot");
        require(isEligible(msg.sender, ballot), "voter not eligible");
        require(e.commitments[msg.sender][ballot] == bytes32(0),
                "already committed for this ballot");
        e.commitments[msg.sender][ballot] = commitment;
        emit Commitment(electionId, msg.sender, ballot, commitment);
    }

    function hasCommitted(uint256 electionId, address voter, uint8 ballot)
        public view returns (bool)
    {
        return _elections[electionId].commitments[voter][ballot] != bytes32(0);
    }

    // ---------------- Reveal phase ----------------
    function revealVote(uint256 electionId, uint8 ballot, uint256 candidateId,
                        bytes32 nonce) external {
        require(electionId == lastElectionId, "not current election");
        Election storage e = _elections[electionId];
        require(e.phase == Phase.Reveal, "not reveal phase");
        require(ballot == NA || ballot == PA, "bad ballot");
        require(isEligible(msg.sender, ballot), "voter not eligible");
        require(e.commitments[msg.sender][ballot] != bytes32(0),
                "no commitment");
        require(!e.voted[msg.sender][ballot], "already voted");
        Candidate storage c = e.candidates[candidateId];
        require(c.active, "invalid candidate");
        require(c.assemblyType == ballot, "candidate assembly mismatch");
        // Constituency must match the voter's registered constituency
        // FOR THIS BALLOT (NA halqa for the NA ballot, PA halqa for PA).
        require(keccak256(bytes(c.constituency)) ==
                keccak256(bytes(voterConstituency[msg.sender][ballot])),
                "constituency mismatch");
        bytes32 expected = hashCommitment(electionId, ballot, candidateId,
                                          nonce, msg.sender);
        require(expected == e.commitments[msg.sender][ballot],
                "commitment mismatch");
        // Count exactly once (voted guard above prevents double counting).
        e.voted[msg.sender][ballot] = true;
        e.totalVotes += 1;
        e.candidateVotes[candidateId] += 1;
        emit Revealed(electionId, msg.sender, ballot, candidateId);
    }

    function hasVoted(uint256 electionId, address voter, uint8 ballot)
        public view returns (bool)
    {
        return _elections[electionId].voted[voter][ballot];
    }

    // ---------------- Results (authoritative on-chain tally) ----------------
    function getResults(uint256 electionId)
        public view returns (uint256 totalVotes, uint256[] memory candidateIds,
                             uint256[] memory voteCounts)
    {
        Election storage e = _elections[electionId];
        candidateIds = e.candidateIds;
        voteCounts = new uint256[](candidateIds.length);
        for (uint256 i = 0; i < candidateIds.length; i++) {
            voteCounts[i] = e.candidateVotes[candidateIds[i]];
        }
        return (e.totalVotes, candidateIds, voteCounts);
    }

    function candidateVoteCount(uint256 electionId, uint256 candidateId)
        public view returns (uint256)
    {
        return _elections[electionId].candidateVotes[candidateId];
    }
}
