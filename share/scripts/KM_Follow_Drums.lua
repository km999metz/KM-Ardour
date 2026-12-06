ardour {
  ["type"] = "EditorAction",
  name = "KM: Follow Selected Drums (Tempo Map)",
  author = "KM Ardour",
  license = "GPL",
  description = [[
Experimental: analyze the selected Drums audio region using Ardour's bundled
QM BarBeat Tracker, then create an audio-following 4/4 tempo map. No audio is
stretched. Make a new session snapshot BEFORE using this script; inspect the
resulting bar grid against kick/snare hits before quantizing MIDI.
]]
}

function factory ()
  local function message (title, body, kind)
    LuaDialog.Message (title, body, kind or LuaDialog.MessageType.Info,
                       LuaDialog.ButtonType.Close):run ()
  end

  local function median (values)
    local v = {}
    for _, x in ipairs (values) do v[#v + 1] = x end
    table.sort (v)
    if #v % 2 == 1 then return v[(#v + 1) / 2] end
    return (v[#v / 2] + v[#v / 2 + 1]) / 2
  end

  return function ()
    local ok, script_error = pcall (function ()
      local title = "KM: Follow Drums"
      local sr = Session:nominal_sample_rate ()
      local selected = {}
      for r in Editor:get_selection ().regions:regionlist ():iter () do
        selected[#selected + 1] = r
      end
      if #selected ~= 1 then
        message (title, "Select exactly ONE audio region on your Drums track, then run this action.",
                 LuaDialog.MessageType.Warning)
        return
      end

      local region = selected[1]
      local audio = region:to_audioregion ()
      if audio:isnil () then
        message (title, "Selected region is not audio.", LuaDialog.MessageType.Error)
        return
      end

      local start = region:position ():samples ()
      if start < 0 then
        message (title, "The selected region has a negative timeline position.", LuaDialog.MessageType.Error)
        return
      end

      local existing = Temporal.TempoMap.read ()
      local meter = existing:meter_at (Temporal.timepos_t (0))
      if math.floor (meter:divisions_per_bar () + 0.5) ~= 4 or
         math.floor (meter:note_value () + 0.5) ~= 4 then
        message (title, "First version supports 4/4 only.", LuaDialog.MessageType.Warning)
        return
      end

      local tracker_id = "libardourvampplugins:qm-barbeattracker"
      local ok_tracker, tracker = pcall (function ()
        return ARDOUR.LuaAPI.Vamp (tracker_id, sr)
      end)
      if not ok_tracker or tracker == nil then
        message (title, "QM BarBeat Tracker is unavailable: " .. tostring (tracker),
                 LuaDialog.MessageType.Error)
        return
      end

      local bars = {}
      local function collect (features)
        local fl = features:table ()[1]  -- QM tracker: output 1 is downbeat/bar estimates
        if fl then
          for feature in fl:iter () do
            if feature.hasTimestamp then
              local offset = Vamp.RealTime.realTime2Frame (feature.timestamp, sr)
              bars[#bars + 1] = start + offset
            end
          end
        end
        return false
      end

      local ok_analyze, analyze_error = pcall (function ()
        tracker:plugin ():setParameter ("Beats Per Bar", 4)
        tracker:analyze (audio:to_readable (), 0, collect)
        collect (tracker:plugin ():getRemainingFeatures ())
        tracker:reset ()
      end)
      if not ok_analyze then
        message (title, "Beat analysis failed: " .. tostring (analyze_error),
                 LuaDialog.MessageType.Error)
        return
      end

      table.sort (bars)
      local uniq = {}
      for _, sample in ipairs (bars) do
        if sample >= 0 and (#uniq == 0 or sample - uniq[#uniq] > sr * 0.08) then
          uniq[#uniq + 1] = sample
        end
      end
      bars = uniq
      if #bars < 4 then
        message (title, "Only " .. #bars .. " bar positions detected; no changes made.\n" ..
                 "Try a longer, rhythmically consistent section of the Drums stem.",
                 LuaDialog.MessageType.Warning)
        return
      end

      local bpms = {}
      for i = 1, #bars - 1 do
        local seconds = (bars[i + 1] - bars[i]) / sr
        local bpm = 240.0 / seconds -- 4 quarter notes per detected bar
        if bpm < 35 or bpm > 250 or bpm ~= bpm then
          message (title, string.format ("Unreliable bar spacing near bar %d (%.1f BPM). No changes made.", i, bpm),
                   LuaDialog.MessageType.Warning)
          return
        end
        bpms[i] = bpm
      end

      local middle = median (bpms)
      for i, bpm in ipairs (bpms) do
        if math.abs (bpm - middle) / middle > 0.28 then
          message (title, string.format ("Beat tracker lost the bar near bar %d (%.1f vs median %.1f BPM). No changes made.",
                 i, bpm, middle), LuaDialog.MessageType.Warning)
          return
        end
      end

      -- Keep the work isolated to sessions with a single base tempo marker.
      for _, sample in ipairs (bars) do
        local marker_position = existing:tempo_at (Temporal.timepos_t (sample)):time ():samples ()
        if marker_position > 0 then
          message (title, "This project already has tempo changes. The prototype will not overwrite or merge them.\n" ..
                   "Use a fresh snapshot with a single starting tempo marker.", LuaDialog.MessageType.Warning)
          return
        end
      end

      -- Any silence before the first downbeat is spanned by an intro tempo.
      local first_seconds = bars[1] / sr
      local seconds_per_bar = 240.0 / middle
      local intro_bars = 0
      local intro_bpm = bpms[1]
      if first_seconds > 0.03 then
        intro_bars = math.max (1, math.floor (first_seconds / seconds_per_bar + 0.5))
        intro_bpm = 240.0 * intro_bars / first_seconds
        if intro_bpm < 35 or intro_bpm > 250 then
          message (title, string.format ("First downbeat at %.2fs cannot safely align with the project start.\n" ..
                   "Choose an earlier drum region or manually anchor the first bar.", first_seconds),
                   LuaDialog.MessageType.Warning)
          return
        end
      end

      local earliest, latest = median (bpms), median (bpms)
      for _, bpm in ipairs (bpms) do
        earliest = math.min (earliest, bpm)
        latest = math.max (latest, bpm)
      end
      local report = string.format (
        "Drum region: %s\nDetected bars: %d\nMedian: %.2f BPM (range %.2f–%.2f)\nFirst detected bar: %.3f sec\nIntro bars: %d\n\n" ..
        "This changes the SESSION TEMPO GRID, not audio playback speed.\n" ..
        "Save a NEW SNAPSHOT first. Review the resulting grid by ear.\n" ..
        "Existing beat-locked MIDI might move.\n\nApply tempo map now?",
        region:name (), #bars, middle, earliest, latest, first_seconds, intro_bars)
      local response = LuaDialog.Message (title, report, LuaDialog.MessageType.Question,
                                          LuaDialog.ButtonType.Yes_No):run ()
      if response ~= 3 then return end -- YES

      local map = Temporal.TempoMap.write_copy ()
      local ok_update, update_error = pcall (function ()
        map:set_tempo (Temporal.Tempo (intro_bpm, intro_bpm, 4), Temporal.timepos_t (0))
        for i, bpm in ipairs (bpms) do
          local beat_index = (intro_bars + i - 1) * 4
          if beat_index > 0 then
            local at = Temporal.timepos_t.from_ticks (beat_index * Temporal.ticks_per_beat)
            map:set_tempo (Temporal.Tempo (bpm, bpm, 4), at)
          end
        end
        Temporal.TempoMap.update (map)
      end)
      if not ok_update then
        Temporal.TempoMap.abort_update ()
        message (title, "Tempo map could not be applied: " .. tostring (update_error),
                 LuaDialog.MessageType.Error)
        return
      end

      message (title, string.format ("Applied %d tempo segments from %s.\n" ..
              "Check the bar lines against the drums before quantizing MIDI.\n" ..
              "This does NOT slow or stretch your Suno stems.", #bpms, region:name ()))
    end)
    if not ok then
      message ("KM: Follow Drums", "Script error: " .. tostring (script_error),
               LuaDialog.MessageType.Error)
    end
  end
end
