from ptzcontrol.motion.zoom_model import ZoomCurve, ZoomModel


def test_linear_glide_and_stop():
    m = ZoomModel(100, 1000, ZoomCurve.linear(100, 1000, 3.0), ZoomCurve.linear(100, 1000, 3.0), pos=100)
    m.command(1000, 0.0)
    assert abs(m.update(1.5) - 550) < 1           # half way after half the time
    m.command(m.predict(1.5), 1.5)                # release -> stop where we are
    assert abs(m.update(3.0) - 550) < 1


def test_piecewise_slower_at_tele():
    # 100->550 takes 1 s, 550->1000 takes 3 s (lens slower at the tele end)
    inc = ZoomCurve.from_knots([[100, 0], [550, 1.0], [1000, 4.0]])
    m = ZoomModel(100, 1000, inc, None, pos=100)
    m.command(1000, 0.0)
    assert abs(m.update(1.0) - 550) < 1
    assert abs(m.update(2.5) - 775) < 1


def test_zoom_out_uses_out_curve():
    out = ZoomCurve.linear(100, 1000, 2.0)            # 2 s from tele to wide
    m = ZoomModel(100, 1000, None, out, pos=1000)
    m.command(100, 0.0)
    assert abs(m.update(1.0) - 550) < 1
    assert abs(m.update(5.0) - 100) < 1


def test_start_latency_holds_then_moves():
    from ptzcontrol.motion.zoom_model import ZoomCurve, ZoomModel
    m = ZoomModel(100, 1000, ZoomCurve.linear(100, 1000, 9.0), ZoomCurve.linear(100, 1000, 9.0),
                  pos=100, start_in_s=0.2, start_out_s=0.3)
    m.command(1000, 0.0)
    assert m.update(0.15) == 100                      # still waiting for the motor
    assert abs(m.update(1.2) - 200) < 1               # 1.0 s of travel at 100 units/s
    assert abs(m.predict(1.2, 0.5) - 250) < 1
    m.command(250, 1.2)                               # same direction: no new start delay
    assert abs(m.update(1.5) - 230) < 1
    m.command(100, 1.5)                               # reversal: waits start_out_s
    assert abs(m.update(1.7) - 230) < 1
    assert abs(m.predict(1.7, 0.2) - 220) < 1         # 0.1 s left to wait, then 0.1 s of travel
