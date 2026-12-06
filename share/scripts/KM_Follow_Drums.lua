ardour {
  ["type"] = "EditorAction",
  name = "KM: Follow Drums - Beat-by-Beat MIDI",
  author = "KM Ardour",
  license = "GPL",
  description = [[
  CAPTURE: Select exactly one Drums audio region and run this action.
  APPLY: Select one or more MIDI regions and run it again.
  Quantizes selected MIDI note starts to each detected drum beat (and optional subdivisions);
  other tracks and the session tempo map are not changed. Experimental 4/4.
  Captured timing remains available until Ardour/script action is restarted.
  ]]
}

function factory ()
  local captured = nil
  local title = "KM: Follow Drums - Beat-by-Beat MIDI"

  local function notify (msg, kind)
    LuaDialog.Message (title, msg, kind or LuaDialog.MessageType.Info,
                       LuaDialog.ButtonType.Close):run ()
  end

  local function middle (values)
    local sorted = {}
    for _, v in ipairs (values) do sorted[#sorted+1] = v end
    table.sort (sorted)
    if #sorted % 2 == 1 then return sorted[(#sorted + 1)/2] end
    return (sorted[#sorted/2] + sorted[#sorted/2+1]) / 2
  end

  local function capture (r)
    local sr = Session:nominal_sample_rate ()
    local ar = r:to_audioregion ()
    local ok_vamp, vamp = pcall (function ()
      return ARDOUR.LuaAPI.Vamp ("libardourvampplugins:qm-barbeattracker", sr)
    end)
    if not ok_vamp or not vamp then
      notify ("Unable to load QM BarBeat Tracker: " .. tostring(vamp), LuaDialog.MessageType.Error)
      return
    end

    local raw_beats = {}
    local raw_bars = {}
    local function collect (features)
      local function add (output, target)
        local list = features:table()[output]
        if list then
          for feature in list:iter () do
            if feature.hasTimestamp then
              target[#target+1] = r:position():samples() +
                Vamp.RealTime.realTime2Frame(feature.timestamp, sr)
            end
          end
        end
      end
      add (0, raw_beats) -- QM output 0: individual beats
      add (1, raw_bars)  -- QM output 1: bar downbeats
      return false
    end
    local success, err = pcall (function ()
      vamp:plugin():setParameter ("Beats Per Bar", 4)
      vamp:analyze (ar:to_readable(), 0, collect)
      collect (vamp:plugin():getRemainingFeatures())
      vamp:reset()
    end)
    if not success then
      notify ("Analysis failed: " .. tostring(err), LuaDialog.MessageType.Error)
      return
    end

    local function dedup (raw)
      table.sort (raw)
      local items = {}
      for _, t in ipairs (raw) do
        if t >= 0 and (#items == 0 or t - items[#items] > sr * 0.08) then
          items[#items+1] = t
        end
      end
      return items
    end
    local beats = dedup (raw_beats)
    local bars = dedup (raw_bars)
    if #beats < 8 then
      notify ("Detected fewer than eight drum beats. Capture a longer rhythmic section.",
              LuaDialog.MessageType.Warning)
      return
    end
    local bpms = {}
    for i = 1, #beats - 1 do
      local bpm = 60 * sr / (beats[i+1] - beats[i])
      if bpm < 35 or bpm > 250 then
        notify (string.format ("Beat %d has unreliable spacing (%.1f BPM). No changes made.", i, bpm),
                LuaDialog.MessageType.Warning)
        return
      end
      bpms[#bpms+1] = bpm
    end
    local bpm = middle (bpms)
    for i, b in ipairs (bpms) do
      if math.abs (b-bpm)/bpm > 0.35 then
        notify (string.format ("Beat detection is inconsistent at beat %d. Try another drum section.", i),
                LuaDialog.MessageType.Warning)
        return
      end
    end
    captured = { beats = beats, bars = bars, sr = sr, name = r:name(), bpm = bpm, session = Session:path() }
    notify (string.format (
      "Captured %d individual drum beats (%d bar markers) from %s.\nMedian beat tempo: %.1f BPM.\n\n" ..
      "Select your MIDI regions, then run this SAME action again.\n" ..
      "The session tempo and audio are unchanged.", #beats, #bars, r:name(), bpm))
  end

  local function apply (regions)
    if not captured or captured.session ~= Session:path() then
      captured = nil
      notify ("Capture your Drums region first, then select MIDI regions.",
              LuaDialog.MessageType.Warning)
      return
    end
    if captured.sr ~= Session:nominal_sample_rate() then
      notify ("The session sample rate changed. Capture the drums again.",
              LuaDialog.MessageType.Warning)
      return
    end

    local choices = {
      {type="dropdown", key="grid", title="Quantize note starts to:",
       values={ ["Quarter notes"] = 4, ["Eighth notes"] = 8, ["Sixteenth notes"] = 16 },
       default="Sixteenth notes"},
      {type="number", key="strength", title="Strength (%)", min=0, max=100,
       step=5, digits=0, default=100}
    }
    local opts = LuaDialog.Dialog (title .. " - Apply to selection", choices):run()
    if not opts then return end
    local grid = tonumber(opts.grid) or 16
    local strength = (tonumber(opts.strength) or 100)/100
    local beats = captured.beats
    local times = {}
    local subdivisions = grid / 4 -- 1/4 = beat, 1/8 = half-beat, 1/16 = quarter-beat
    for i=1,#beats-1 do
      local duration = beats[i+1]-beats[i]
      for k=0,subdivisions-1 do
        times[#times+1] = math.floor(beats[i] + k * duration/subdivisions + 0.5)
      end
    end
    times[#times+1] = beats[#beats]

    local tm = Temporal.TempoMap.read ()
    local count, moved = 0, 0
    for _, r in ipairs(regions) do
      local mr = r:to_midiregion()
      local mm = mr:midi_source(0):model()
      if not mm or mm:isnil() then
        notify ("A selected MIDI region has no editable model. No further changes made.",
                LuaDialog.MessageType.Error)
        return
      end
      local region_beats = tm:quarters_at (r:position())
      local source_start = r:start():beats()
      local source_end = source_start + r:length():beats()
      local beat_offset = region_beats - source_start
      local command = mm:new_note_diff_command("KM Follow Each Drum Beat")
      local region_moved = 0

      for note in ARDOUR.LuaAPI.note_list(mm):iter() do
        local old = note:time()
        if source_start <= old and old < source_end then
          local abs_beat = old + beat_offset
          local sample = tm:sample_at(Temporal.timepos_t.from_ticks(abs_beat:to_ticks()))
          if beats[1] <= sample and sample <= beats[#beats] then
            local low, high = 1, #times
            while low < high do
              local mid = math.floor((low+high)/2)
              if times[mid] < sample then low = mid+1 else high = mid end
            end
            local nearest = low
            if nearest > 1 and math.abs(times[nearest-1]-sample) < math.abs(times[nearest]-sample) then
              nearest = nearest-1
            end
            local desired_sample = sample + (times[nearest]-sample)*strength
            local new_abs_beat = tm:quarters_at (Temporal.timepos_t(math.floor(desired_sample+0.5)))
            local new_time = new_abs_beat-beat_offset
            if new_time < source_start then new_time=source_start end
            if new_time < source_end and new_time ~= old then
              command:remove(note)
              command:add(ARDOUR.LuaAPI.new_noteptr(note:channel(),new_time,
                             note:length(),note:note(),note:velocity()))
              region_moved=region_moved+1
            end
          end
        end
      end
      if region_moved > 0 then
        mm:apply_command(Session,command)
      end
      count=count+1
      moved=moved+region_moved
    end
    notify (string.format("Adjusted %d notes across %d selected MIDI regions.\n" ..
           "Everything else, including the session tempo map, was left unchanged.",moved,count))
  end

  return function ()
    local ok, err=pcall(function ()
      local all, aud, midi = {}, {}, {}
      for r in Editor:get_selection().regions:regionlist():iter() do
        all[#all+1]=r
        if not r:to_audioregion():isnil() then aud[#aud+1]=r end
        if not r:to_midiregion():isnil() then midi[#midi+1]=r end
      end
      if #all==1 and #aud==1 then
        capture(aud[1])
      elseif #midi>0 and #aud==0 then
        apply(midi)
      else
        notify("To CAPTURE: select one Drums audio region.\n" ..
               "To APPLY: select one or more MIDI regions (no audio regions).",
               LuaDialog.MessageType.Warning)
      end
    end)
    if not ok then notify("Script error: "..tostring(err),LuaDialog.MessageType.Error) end
  end
end
