/* KM Ardour portable tracks. GPL-2.0-or-later */
#pragma once

#include <archive.h>
#include <archive_entry.h>
#include <fcntl.h>
#include <unistd.h>

#include <cstdio>
#include <cstdlib>
#include <cstdint>
#include <filesystem>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

namespace KMTrack {

/* A stored ZIP allows streaming even very large original takes, with CRC
 * checks on both the manifest and payload. The only member names we accept
 * are track.xml and consecutively numbered blobs. Never extract by pathname. */
constexpr size_t max_manifest = 128 * 1024 * 1024;
using File = std::unique_ptr<FILE, int (*) (FILE*)>;

inline void require_track (bool ok, const char* message)
{
	if (!ok) {
		throw std::runtime_error (message);
	}
}

inline void write_package (std::string const& path, std::string const& xml, std::vector<std::string> const& files)
{
	require_track (!xml.empty () && xml.size () <= max_manifest, "The track settings are too large to package.");
	std::string temp = path + ".XXXXXX";
	int fd = mkstemp (&temp[0]);
	require_track (fd >= 0, "Cannot create the track package in that folder.");
	try {
		std::unique_ptr<struct archive, decltype (&archive_write_free)> writer (archive_write_new (), archive_write_free);
		auto a = writer.get ();
		require_track (a && archive_write_set_format_zip (a) == ARCHIVE_OK &&
		       archive_write_zip_set_compression_store (a) == ARCHIVE_OK &&
		       archive_write_open_fd (a, fd) == ARCHIVE_OK, "Cannot open the track package for writing.");

		auto header = [a] (std::string const& name, int64_t size) {
			std::unique_ptr<archive_entry, decltype (&archive_entry_free)> e (archive_entry_new (), archive_entry_free);
			require_track (bool (e), "Cannot allocate a track package entry.");
			archive_entry_set_pathname (e.get (), name.c_str ());
			archive_entry_set_filetype (e.get (), AE_IFREG);
			archive_entry_set_perm (e.get (), 0600);
			archive_entry_set_size (e.get (), size);
			require_track (archive_write_header (a, e.get ()) == ARCHIVE_OK, "Cannot write a track package header.");
		};
		header ("track.xml", xml.size ());
		require_track (archive_write_data (a, xml.data (), xml.size ()) == static_cast<la_ssize_t> (xml.size ()),
		       "Cannot write the track settings.");
		std::vector<char> buf (256 * 1024);
		for (size_t i = 0; i < files.size (); ++i) {
			File in (std::fopen (files[i].c_str (), "rb"), std::fclose);
			require_track (in && std::filesystem::is_regular_file (files[i]), "Cannot open a file used by this track.");
			auto left = std::filesystem::file_size (files[i]);
			header (std::to_string (i), left);
			while (left) {
				size_t n = std::fread (buf.data (), 1, buf.size (), in.get ());
				require_track (n && n <= left && archive_write_data (a, buf.data (), n) == static_cast<la_ssize_t> (n),
				       "Cannot copy the track media. Check the original files and free disk space.");
				left -= n;
			}
			require_track (std::fgetc (in.get ()) == EOF && !std::ferror (in.get ()), "A track file changed during the copy.");
		}
		require_track (archive_write_close (a) == ARCHIVE_OK, "Cannot finish writing the track package.");
		writer.reset ();
		int result = ::close (fd);
		fd = -1;
		require_track (result == 0 && std::rename (temp.c_str (), path.c_str ()) == 0, "Cannot save the track package.");
	} catch (...) {
		if (fd >= 0) { ::close (fd); }
		std::remove (temp.c_str ());
		throw;
	}
}

class Reader {
	std::unique_ptr<struct archive, decltype (&archive_read_free)> reader;
	uintmax_t remaining;
	size_t next = 0;

	template<typename Sink>
	void read_entry (std::string const& expected, uintmax_t limit, Sink sink)
	{
		auto a = reader.get ();
		archive_entry* e = nullptr;
		require_track (archive_read_next_header (a, &e) == ARCHIVE_OK && archive_entry_pathname (e) &&
		       expected == archive_entry_pathname (e) && archive_entry_filetype (e) == AE_IFREG &&
		       !archive_entry_hardlink (e) && !archive_entry_symlink (e) && archive_entry_size_is_set (e) &&
		       archive_entry_size (e) >= 0, "Invalid or incomplete KM track package.");
		auto left = static_cast<uintmax_t> (archive_entry_size (e));
		require_track (left <= limit && left <= remaining, "Invalid track package size.");
		remaining -= left;
		std::vector<char> buf (256 * 1024);
		for (;;) {
			auto n = archive_read_data (a, buf.data (), buf.size ());
			require_track (n >= 0 && static_cast<uintmax_t> (n) <= left, "Damaged track package data.");
			if (!n) { break; }
			sink (buf.data (), static_cast<size_t> (n));
			left -= n;
		}
		require_track (left == 0, "Truncated track package.");
	}

public:
	explicit Reader (std::string const& path)
		: reader (archive_read_new (), archive_read_free)
		, remaining (std::filesystem::file_size (path))
	{
		require_track (reader && archive_read_support_format_zip_seekable (reader.get ()) == ARCHIVE_OK &&
		       archive_read_open_filename (reader.get (), path.c_str (), 65536) == ARCHIVE_OK,
		       "Cannot open this file as a KM track package.");
	}

	std::string manifest ()
	{
		std::string xml;
		read_entry ("track.xml", max_manifest, [&xml] (char const* data, size_t n) { xml.append (data, n); });
		require_track (!xml.empty () && xml.find ('\0') == std::string::npos && xml.find ("<!DOCTYPE") == std::string::npos,
		       "Invalid track manifest.");
		return xml;
	}

	void extract (std::string const& output)
	{
		int fd = ::open (output.c_str (), O_CREAT | O_WRONLY | O_EXCL, 0600);
		require_track (fd >= 0, "Cannot create a new file in the destination session.");
		try {
			File out (fdopen (fd, "wb"), std::fclose);
			if (!out) {
				::close (fd);
				throw std::runtime_error ("Cannot open the new session file.");
			}
			read_entry (std::to_string (next++), remaining, [&out] (char const* data, size_t n) {
				require_track (std::fwrite (data, 1, n, out.get ()) == n, "Cannot write media. Check free disk space.");
			});
			require_track (std::fclose (out.release ()) == 0, "Cannot finish writing media.");
		} catch (...) {
			std::remove (output.c_str ());
			throw;
		}
	}

	void finish ()
	{
		archive_entry* e = nullptr;
		require_track (archive_read_next_header (reader.get (), &e) == ARCHIVE_EOF && archive_read_close (reader.get ()) == ARCHIVE_OK,
		       "Unexpected data in the track package.");
	}
};
} // namespace KMTrack
