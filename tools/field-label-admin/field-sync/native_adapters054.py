"""Native 049 operator loop and durable reread with explicit managed device/store and NG hooks.

Pinned copies of just the two released functions avoid editing the installed runtime. All operational
actions, SQLite transactions, confirmation identities, and shutter/issuer ownership stay with 049.
"""
from field_replacement.weigh.__main__ import (LanguagePreferences, LocalUI, ScannerAttempts, Thread, VERSION,
    WeighApp, _Printer, _Scale, _open_approved, apply_scanner_attempt_settings, issuer_policy, monotonic, now, write_json)
from field_agent.weigh.store import (CODE, DEVICES, SCAN_RESULTS, SOURCES, classify, event_time, expected_lane,
    json, re, scan_slot, sqlite3, timestamp, _id, _json)

def managed_operate(data, runtime, device_factory, store_factory):
    import tkinter as tk
    from field_replacement.weigh.live_settings import LiveSettings, load_active
    from field_replacement.weigh.station.device_controls import DeviceOwners
    from field_replacement.weigh.station.operator import OperatorWindow
    from field_replacement.weigh.station.records import OperatorRecords

    preparing_since = monotonic()
    settings = load_active(runtime.ledger, _open_approved(data, runtime))
    if any("label_revision" in recipe for recipe in settings.render_recipes.values()):
        settings.record_recipes()

    def make_owners(setting):
        scanner_config = apply_scanner_attempt_settings(data, setting.devices.get("scanner", {}))
        scale, printer, scanner, signal = device_factory(setting, scanner_config=scanner_config,
                                                       printer_preflight_timeout=2.0)
        try:
            scanner.enable_reassignment(runtime.ledger, mode=setting.mode)
        except Exception:
            signal.close()
            raise
        return _Scale(scale, runtime), _Printer(printer, runtime), scanner, signal

    attempts = ScannerAttempts(runtime.log)
    devices = make_owners(settings)

    def changed(*, state_changed, activity):
        runtime.uploader.wake(state_changed=state_changed)

    app = WeighApp(runtime.ledger, settings, devices, changed, store_factory=store_factory,
                   scanner_attempt=attempts.record)
    app.set_operator_active(False)
    manager = LiveSettings(app)
    owners = DeviceOwners(app, runtime.stop, lambda exc: runtime.log.fault("program", "weigh_worker_failed", exc),
                          make_owners)
    records = OperatorRecords(app.store, lambda exc: runtime.log.fault("program", "operator_history_unavailable", exc))
    runtime.issuer_heartbeat = lambda: issuer_policy.heartbeat(runtime.ledger)
    prefs = LanguagePreferences(data)
    if not prefs.persisted:
        prefs.set(runtime.settings["language"])
    state = {}

    def snapshot():
        return state

    def action(name, information):
        if runtime.stop.is_set():
            raise ValueError("The station is shutting down")
        return app.action(name, information)

    threads = []

    def loop(target):
        try:
            target(runtime.stop)
        except Exception as exc:
            runtime.state = "fault"
            runtime.stop.set()
            runtime.log.fault("program", "weigh_worker_failed", exc)

    def refresh():
        nonlocal state
        apps, additions, _, failed = app.health()
        if apps[0]["last_work_at"]:
            runtime.last_work(apps[0]["last_work_at"])
        runtime.state = apps[0]["state"]
        for device in additions:
            runtime.set_device(device["device"], device["state"], device["last_input_at"])
        weigh = app.snapshot()
        state = {"station_id": runtime.ledger.station_id, "agent_version": VERSION,
                 "clock_offset_seconds": runtime.uploader.clock_offset_seconds,
                 "heartbeat_error": runtime.uploader.heartbeat_error, "apps": apps,
                 "devices": additions, "outbox": runtime.uploader.status(), "weigh": weigh,
                 "operator_records": records.snapshot(weigh, now())}
        return {
            "version": VERSION, "station_id": runtime.ledger.station_id,
            "state": runtime.state, "storage_fault": failed, "language": prefs.get(),
            "queue": weigh["queue"], "devices": additions,
            "scanner_attempts_not_logged": attempts.not_logged,
            "heartbeat": runtime.uploader.heartbeat_error or (
                "accepted" if runtime.uploader.clock_offset_seconds is not None else "waiting_or_unconfigured"
            ),
        }

    ui = LocalUI(lambda: {key: value for key, value in state.items()
                          if key not in {"weigh", "operator_records"}}, port=8785, language=prefs)
    old = {}
    due = 0.0

    def update_status():
        nonlocal due
        status = refresh()
        weigh = state["weigh"]
        for name in ("last_result", "last_reread"):
            recent = weigh[name]
            if recent and old.get(name) != recent["seq"]:
                old[name] = recent["seq"]
                runtime.log.record("program", name, event_seq=recent["seq"],
                                   result=recent.get("result") or recent.get("status"),
                                   reservation_blocked=recent.get("reservation_blocked"))
        queue = status["queue"]
        if queue != old.get("queue"):
            old["queue"] = queue
            runtime.log.record("program", "queue_state", **queue)
        if monotonic() >= due:
            runtime.storage.maintain(idle=not any(queue[item] for item in ("waiting", "dispatching", "peel_wait")))
            status["storage"] = runtime.storage.status()
            status["startup_runtime_ms"] = startup_runtime_ms
            write_json(data / "status.json", status)
            due = monotonic() + 5.0

    window = None
    try:
        window = tk.Tk()
        window.withdraw()

        def callback_failed(_kind, exc, _trace):
            runtime.log.fault("program", "operator_window_failed", exc)
            runtime.stop.set()
            window.quit()

        window.report_callback_exception = callback_failed
        operator = OperatorWindow(window, app, prefs, snapshot, action, runtime.stop, manager, owners)
        ui.start()

        def run_status(stop):
            update_status()
            while not stop.wait(0.25):
                update_status()

        startup_runtime_ms = round((monotonic() - preparing_since) * 1000)
        for target in (run_status,):
            thread = Thread(target=loop, args=(target,), name=target.__name__, daemon=True)
            thread.start()
            threads.append(thread)
        owners.start()
        window.deiconify()
        window.mainloop()
    finally:
        runtime.stop.set()
        app.print_wake.set()
        ui.stop()
        if window is not None and "operator" in locals():
            operator.finish_test()
        owners.stop()
        if window is not None:
            window.destroy()
        for thread in threads:
            thread.join(5)
        if any(thread.is_alive() for thread in threads):
            raise RuntimeError("A hardware worker did not stop; treat any pending dispatch as uncertain")
        app.stop()


def managed_reread(self, barcode, device, *, source="serial", request_id=None, moment=None, keyboard_slot=None):
    if not isinstance(barcode, str) or len(barcode) > 512 or device not in DEVICES or source not in SOURCES:
        raise ValueError("Invalid scan evidence")
    if keyboard_slot is not None and (device != "KEYBOARD" or source not in ("keyboard", "manual")
                                      or keyboard_slot not in ("A", "B")):
        raise ValueError("Invalid keyboard scan slot")
    request_id = request_id or _id("scan-")
    if not isinstance(request_id, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,120}", request_id):
        raise ValueError("Invalid scan request ID")
    product = self.product
    code = barcode.strip().upper()
    slot = keyboard_slot or scan_slot(device, expected_lane(product))
    mode = {"manual": "manual", "demo": "test"}.get(source, self.settings.mode)
    identity = _json([device, source, slot, product.version, mode])
    with self.ledger.transaction() as conn:
        saved = conn.execute("SELECT * FROM weigh_scans WHERE request_id=?", (request_id,)).fetchone()
        if saved:
            original = json.loads(saved["response"])
            if (identity != saved["identity"] or barcode != saved["raw_barcode"]
                    or (moment is not None and timestamp(event_time(moment)) != original["time"])):
                raise ValueError("Scan request ID was reused with different evidence")
            return dict(original, seq=saved["seq"])
        moment = timestamp(event_time(moment)) if moment is not None else self.clock()
        match = None
        first = None
        try:
            if CODE.fullmatch(code):
                match = self._lookup(conn, code)
                first = self._first_confirmation(conn, code)
        except (sqlite3.Error, OSError, ValueError, TypeError):
            data = {"status": "ledger_error", "label_origin": "unknown", "part_no": "", "job_id": None}
        else:
            data = classify(code, job=match, first=first[0] if first else None, product=product,
                            all_products=self.settings.products, codes=self.settings.code, slot=slot, source=source,
                            calendar_date=event_time(moment).date())
        if data["status"] == "ok" and not self.additional_read_rule(code, product, slot):
            data.update(status="review_required", parse_error="wj_reading_rule")
        if match and match["mode"] != self.settings.mode and data["status"] == "ok":
            data.update(status="review_required", parse_error="mode_mismatch")
        data.update(time=moment, barcode=code, device=device)
        normalized = code.replace("\0", "")
        sent = normalized if len(normalized.encode("utf-8")) <= 256 else None
        detail = {"label_origin": data["label_origin"], "legacy_slot": slot, "source": source,
                  "expected_device": expected_lane(product), "expected_part_no": product.profile.part_no,
                  "expected_model": product.profile.size}
        detail.update({key: data[key] for key in ("label_index", "duplicate_of", "parse_error", "print_date", "print_status",
                                                  "model", "product_size", "product_group")
                       if key in data})
        if sent != code:
            detail["source_value_omitted"] = True
        result, reason = SCAN_RESULTS[data["status"]]
        seq = self._emit(conn, "label.reread", reason, result=result, moment=moment, mode=mode, barcode=sent,
                         device=device, part_no=data["part_no"] or None, status_raw=data["status"], detail=detail,
                         ref={"job_id": data["job_id"]} if data["job_id"] else {})
        data["seq"] = seq
        if data["status"] == "ok":
            data.update(self._reread_details(conn, data))
        conn.execute("INSERT INTO weigh_scans VALUES(?,?,?,?,?)", (request_id, seq, identity, barcode, _json(data)))
        if data["status"] == "ok":
            conn.execute("INSERT INTO weigh_confirmations VALUES(?,?,?)", (self.settings.mode, code, seq))
        return data
