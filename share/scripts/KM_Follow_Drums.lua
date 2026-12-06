ardour {
  ["type"] = "EditorAction",
  name = "KM: Follow Drums - Selective MIDI",
  author = "KM Ardour",
  license = "GPL",
  description = [[
  CAPTURE: Select exactly one Drums audio region and run this action.
  APPLY: Select one or more MIDI regions and run it again.
  Quantizes only notes inside the selected MIDI regions to the captured drum bars;
  other tracks and the session tempo map are not changed. Experimental 4/4.
  Captured timing remains available until Ardour/script action is restarted.
  ]]
}

function factory ()
  local captured = nil
  local title = "KM: Follow Drums - Selective MIDI"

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

    local raw = {}
    local function collect (features)
      local list = features:table()[1]
      if list then
        for feature in list:iter () do
          if feature.hasTimestamp then
            raw[#raw+1] = r:position():samples() +
              Vamp.RealTime.realTime2Frame(feature.timestamp, sr)
          end
        end
      end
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

    table.sort(raw)
    local bars = {}
    for _, t in ipairs(raw) do
      if t >= 0 and (#bars == 0 or t - bars[#bars] > sr * 0.08) then
        bars[#bars+1] = t
      end
    end
    if #bars < 3 then
      notify ("Not enough drum bars detected. Select a longer Drums region.",
              LuaDialog.MessageType.Warning)
      return
    end
    local bpms = {}
    for i = 1, #bars - 1 do
      local bpm = 240 * sr / (bars[i+1] - bars[i])
      if bpm < 35 or bpm > 250 then
        notify ("Drum analysis produced unreliable bar spacing. No changes made.",
                LuaDialog.MessageType.Warning)
        return
      end
      bpms[#bpms+1] = bpm
    end
    local bpm = middle(bpms)
    for _, b in ipairs(bpms) do
      if math.abs(b-bpm)/bpm > 0.28 then
        notify ("Bar detection is inconsistent. Try a more rhythmic section.",
                LuaDialog.MessageType.Warning)
        return
      end
    end
    captured = { bars = bars, sr = sr, name = r:name(), bpm = bpm, session = Session:path() }
    notify (string.format (
      "Captured %d drum bars from %s (median %.1f BPM).\n\n" ..
      "NOW: Select the MIDI clip(s) you want to quantize, then run this SAME action again.\n" ..
      "No session tempo or audio has been changed.", #bars, r:name(), bpm))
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
    local bars = captured.bars
    local times = {}
    for i=1,#bars-1 do
      local duration = bars[i+1]-bars[i]
      for k=0,grid-1 do
        times[#times+1] = math.floor(bars[i] + k * duration/grid + 0.5)
      end
    end
    times[#times+1] = bars[#bars]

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
      local command = mm:new_note_diff_command("KM Follow Drums Selected MIDI")
      local region_moved = 0

      for note in ARDOUR.LuaAPI.note_list(mm):iter() do
        local old = note:time()
        if source_start <= old and old < source_end then
          local abs_beat = old + beat_offset
          local sample = tm:sample_at(Temporal.timepos_t.from_ticks(abs_beat:to_ticks()))
          if bars[1] <= sample and sample <= bars[#bars] then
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
