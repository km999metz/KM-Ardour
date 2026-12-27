/* KM Ardour track container test. GPL-2.0-or-later */
#include "km_track_archive.h"
#include <cassert>
#include <fstream>
#include <iterator>
#include <iostream>

namespace fs = std::filesystem;
using namespace KMTrack;
using std::string;

static string read_all (const string& path)
{
	std::ifstream f (path, std::ios::binary);
	return string (std::istreambuf_iterator<char> (f), std::istreambuf_iterator<char> ());
}

template<class F> static void rejects (F f)
{
	try { f (); } catch (std::runtime_error const&) { return; }
	throw std::runtime_error ("Expected a failed operation");
}

int main ()
{
	char tmp[] = "/tmp/kmtrack-XXXXXX";
	auto cwd = fs::current_path ();
	auto dir = mkdtemp (tmp);
	if (!dir) { return 1; }
	fs::current_path (dir);
	string const xml = "<KMTrack name=\"Café &amp; Voice\"/>";
	string const path = "One take.kmtrack";
	string bytes (1050003, 'z');
	bytes.replace (1024, 7, string ("a\0bcdef", 7));
	std::ofstream ("take.wav", std::ios::binary) << bytes;
	std::ofstream ("empty.mid", std::ios::binary);
	write_package (path, xml, {"take.wav", "empty.mid"});
	auto original = read_all (path);
	rejects ([&] { write_package (path, xml, {"missing.wav"}); });
	assert (read_all (path) == original);
	{
		Reader r (path);
		assert (r.manifest () == xml);
		rejects ([&] { r.extract ("take.wav"); });
		r.extract ("new.wav");
		r.extract ("new.mid");
		r.finish ();
		assert (read_all ("new.wav") == bytes && fs::file_size ("new.mid") == 0);
	}
	auto broken = original;
	broken.at (broken.find (bytes) + 100) ^= 1;
	std::ofstream ("damaged", std::ios::binary) << broken;
	rejects ([] { Reader r ("damaged"); r.manifest (); r.extract ("bad.wav"); });
	assert (!fs::exists ("bad.wav"));
	std::ofstream ("truncated", std::ios::binary) << original.substr (0, original.size () / 2);
	rejects ([] { Reader r ("truncated"); r.manifest (); });
	write_package (path, xml, {});
	Reader r (path);
	assert (r.manifest () == xml);
	r.finish ();
	fs::current_path (cwd);
	fs::remove_all (dir);
	std::cout << "PASS package round trip, damaged media, truncation, overwrite and empty tracks\n";
}
