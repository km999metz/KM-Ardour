// SPDX-License-Identifier: GPL-2.0-or-later
// c++ -std=c++17 -Ilibs/ardour tools/km/tests/midi_expression_check.cc -o /tmp/km-expression
#include "ardour/km_midi_expression.h"
#include <cassert>
#include <vector>
using namespace ARDOUR::KMExpression;
int main ()
{
	for (unsigned ch = 0; ch < 16; ++ch) {
		Releases r;
		std::vector<Message> out;
		auto flush = [&] () { r.finish ([&] (Message m) { out.push_back (m); }); };
		auto feed = [&] (unsigned type, unsigned key, unsigned val) {
			auto m = encode (type | ch, key, val);
			r.observe (m.data, m.size ());
		};
		for (unsigned v = 0; v < 16384; ++v) {
			auto m = encode (0xe0 | ch, 0, v);
			assert (m.data[1] + 128u * m.data[2] == v);
			r.observe (m.data, m.size ());
		}
		feed (0xb0, 1, 47);
		feed (0xb0, 64, 127);
		feed (0xb0, 11, 77);
		feed (0xd0, 0, 44);
		for (auto cc : {0, 7, 10, 32, 98, 101, 120, 123}) feed (0xb0, cc, 100);
		flush ();
		assert (out.size () == 5);
		assert (out[0].data[1] == 1 && out[0].data[2] == 0);
		assert (out[1].data[1] == 11 && out[1].data[2] == 127);
		assert (out[2].data[1] == 64 && out[2].data[2] == 0);
		assert (out[3].size () == 2 && out[3].data[1] == 0);
		assert (out[4].data[0] == (0xe0 | ch) && out[4].data[1] == 0 && out[4].data[2] == 64);
		out.clear ();
		feed (0xe0, 0, 500);
		feed (0xe0, 0, 8192);
		feed (0xb0, 64, 127);
		feed (0xb0, 64, 0);
		flush ();
		assert (out.empty ());
	}
}
