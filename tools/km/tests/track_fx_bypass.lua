-- Run with the packaged ardour9-lua: script.lua <new session directory> <create|reopen>
local directory, mode = arg[1], arg[2]
local title = "Track FX check"

if mode == "reopen" then
	assert (load_session (directory, title))
	local audio = Session:route_by_name ("Audio test")
	assert (not audio:isnil () and not audio:fx_bypassed ())
	assert (audio:nth_plugin (0):active () and not audio:nth_plugin (1):active ())
	assert (audio:nth_send (0):active ())
	print ("Track FX reopen passed")
	return
end
assert (mode == "create" and create_session (directory, title, 48000))
local order = ARDOUR.PresentationInfo.max_order
local normal = ARDOUR.TrackMode.Normal
local group = ARDOUR.RouteGroup ()

local function insert (track, uri, position)
	local p = ARDOUR.LuaAPI.new_plugin (Session, uri, ARDOUR.PluginType.LV2, "")
	assert (not p:isnil (), uri)
	assert (track:add_processor_by_index (p, position, nil, true) == 0, uri)
	return p
end

local audio = Session:new_audio_track (2, 2, group, 1, "Audio test", order, normal, true):front ()
local eq = insert (audio, "urn:ardour:a-eq", 0)
local comp = insert (audio, "urn:ardour:a-comp", 1)
local send = ARDOUR.LuaAPI.new_send (Session, audio, audio:amp ())
assert (not send:isnil ())
send:activate ()
comp:deactivate ()

local midi = Session:new_midi_track (ARDOUR.ChanCount (ARDOUR.DataType ("midi"), 1),
	ARDOUR.ChanCount (ARDOUR.DataType ("audio"), 2), false, ARDOUR.PluginInfo (), nil,
	group, 1, "Instrument test", order, normal, true):front ()
local synth = insert (midi, "https://community.ardour.org/node/7596", 0)
local midi_eq = insert (midi, "urn:ardour:a-eq", 1)
local gain = audio:gain_control ():get_value ()
local pan = audio:pan_azimuth_control ():get_value ()
audio:set_fx_bypassed (true)
assert (audio:fx_bypassed () and not eq:active () and not comp:active () and not send:active ())
assert (audio:gain_control ():get_value () == gain and audio:pan_azimuth_control ():get_value () == pan)
assert (audio:amp ():active () and audio:main_outs ():active ())
assert (not midi:fx_bypassed () and synth:active () and midi_eq:active ())
midi:set_fx_bypassed (true)
assert (synth:active () and not midi_eq:active ())
midi:set_fx_bypassed (false)
assert (synth:active () and midi_eq:active ())
audio:set_fx_bypassed (false)
assert (eq:active () and not comp:active () and send:active ())
audio:set_fx_bypassed (true)
assert (Session:save_state ("", false, false, false) == 0)
print ("Track FX create passed")
