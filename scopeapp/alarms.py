from .integration import measure, pulse_window


def analyze(waves, run):
    results, alarms = {}, []
    shared = None
    pulse_error = None
    if run.window == "pulse":
        try:
            shared = pulse_window(waves[run.trigger.channel], run.trigger)
        except ValueError as exc:
            pulse_error = str(exc)
    elif run.window == "shared" and run.channels:
        common = next(iter(run.channels.values()))
        shared = common.start, common.end
    for channel, cfg in run.channels.items():
        if not cfg.enabled:
            continue
        try:
            if pulse_error:
                raise ValueError(pulse_error)
            result = measure(waves[channel], cfg, shared or (cfg.start, cfg.end))
        except ValueError as exc:
            results[channel] = {"error": str(exc)}
            continue
        results[channel] = result
        value = result[cfg.alarm_metric]
        if ((cfg.low is not None and value < cfg.low)
                or (cfg.high is not None and value > cfg.high)):
            results[channel]["alarm"] = True
            unit = result["area_unit"] if cfg.alarm_metric == "area" else result["unit"]
            alarms.append(f"CH{channel} {cfg.alarm_metric} = {value:.8g} {unit} 超限")
    return results, alarms
