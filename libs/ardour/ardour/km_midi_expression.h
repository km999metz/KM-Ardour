// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <cstdint>
#include <map>

namespace ARDOUR { namespace KMExpression {

// Values which have a meaningful performance rest position. Never send
// bank, patch, volume, pan, RPN, NRPN, mode or blanket controller resets.
inline bool performance_cc (unsigned cc)
{
	switch (cc) {
	case 1: case 2: case 4: case 11:
	case 64: case 65: case 66: case 67: case 68: case 69: case 74:
		return true;
	default:
		return false;
	}
}

struct Message {
	uint8_t data[3];
	unsigned size () const { return (data[0] & 0xf0) == 0xd0 ? 2 : 3; }
};

inline Message encode (unsigned status, unsigned id, unsigned value)
{
	Message m = {{static_cast<uint8_t> (status), 0, 0}};
	switch (status & 0xf0) {
	case 0xe0:
		m.data[1] = value & 127;
		m.data[2] = (value >> 7) & 127;
		break;
	case 0xd0:
		m.data[1] = value & 127;
		break;
	default:
		m.data[1] = id & 127;
		m.data[2] = value & 127;
	}
	return m;
}

// Non-realtime playlist render only. Track the actual mapped, audible
// events. Release only controllers left displaced by the performance.
class Releases {
	std::map<unsigned, Message> pending;
public:
	void observe (const uint8_t* p, unsigned n)
	{
		if (!p || n < 2) return;
		unsigned type = p[0] & 0xf0;
		if (type != 0xd0 && n < 3) return;
		unsigned id = 0, value = 0, rest = 0;
		switch (type) {
		case 0xe0: value = p[1] + 128u * p[2]; rest = 8192; break;
		case 0xd0: value = p[1]; break;
		case 0xb0:
			if (!performance_cc (p[1])) return;
			id = p[1];
			value = p[2];
			rest = id == 11 ? 127 : (id == 74 ? 64 : 0);
			break;
		default: return;
		}
		unsigned key = (p[0] << 8) | id;
		if (value == rest) pending.erase (key);
		else pending[key] = encode (p[0], id, rest);
	}

	template <typename Emit> void finish (Emit emit)
	{
		for (auto const& item : pending) emit (item.second);
		pending.clear ();
	}
};
} }
