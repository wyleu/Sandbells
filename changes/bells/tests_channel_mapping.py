"""The Bells page's channel mapping: which bell and head is on each concentrator channel."""

from datetime import datetime, timedelta, timezone as dt_timezone
from unittest import mock

from django.test import TestCase
from django.urls import reverse

from bells import bell_map, channel_mapping as CM
from events.mapping import ChannelMapper
from events.models import ChannelMap
from heads import capture
from heads.models import Head

LONG_AGO = datetime(2026, 11, 3, 12, 0, tzinfo=dt_timezone.utc)
FIRST_CH, SECOND_CH, THIRD_CH, LAST_CH = 1, 2, 3, 8
TENOR, TREBLE, SECOND_BELL = 8, 1, 2
NOT_LOCAL = "8.8.8.8"


def rows_of(ch):
    return list(ChannelMap.objects.filter(src=CM.SRC, ch=ch).order_by("valid_from"))


def bell_on(ch):
    return CM.current().bells[ch]


class MappingBase(TestCase):
    url = None

    def setUp(self):
        self.url = reverse("chime_bells")
        # channel 1 = tenor (head 11), channel 2 = treble (head 12), channel 3 = bell 2 (no head)
        for ch, bell in ((FIRST_CH, TENOR), (SECOND_CH, TREBLE), (THIRD_CH, SECOND_BELL)):
            ChannelMap.objects.create(src=CM.SRC, ch=ch, bell=bell, valid_from=LONG_AGO)
        self.h11 = Head.objects.create(label="11", channel=FIRST_CH, bell=TENOR)
        self.h12 = Head.objects.create(label="12", channel=SECOND_CH, bell=TREBLE)
        self.h13 = Head.objects.create(label="13")

    def form(self, **picks):
        """The form as the page would send it now, with some picks changed:
        bell3="" / head2="13" (channel number after the field)."""
        state = CM.current()
        data = {CM.VERSION_FIELD: state.version}
        for ch in CM.CHANNELS:
            data[CM.BELL_FIELD % ch] = "" if state.bells[ch] is None else str(state.bells[ch])
            data[CM.HEAD_FIELD % ch] = state.heads[ch] or ""
        for key, value in picks.items():
            kind, ch = key[:-1], int(key[-1])
            data[CM.BELL_FIELD % ch if kind == "bell" else CM.HEAD_FIELD % ch] = value
        return data

    def post(self, data, **extra):
        return self.client.post(self.url, data, **extra)


class PageTests(MappingBase):
    def test_the_page_has_eight_rows_with_pickers_and_one_save(self):
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        self.assertEqual(body.count('class="map-row"'), len(CM.CHANNELS))
        for ch in CM.CHANNELS:
            self.assertContains(r, "Channel %d" % ch)
            self.assertContains(r, 'name="%s"' % (CM.BELL_FIELD % ch))
            self.assertContains(r, 'name="%s"' % (CM.HEAD_FIELD % ch))
        self.assertEqual(body.count('type="submit"'), 1)
        self.assertContains(r, ">Save<")
        self.assertContains(r, 'name="%s" value="%s"' % (CM.VERSION_FIELD, CM.current().version))

    def test_a_row_shows_the_colour_and_cable_of_the_bell_on_it(self):
        colours, _src = bell_map.colours()
        cables = bell_map.cable_names()
        body = self.client.get(self.url).content.decode()
        first_row = body.split('class="map-row"')[1].split("</div>")[0]
        self.assertIn("background: %s" % colours[TENOR], first_row)
        self.assertIn(">%s<" % cables[TENOR], first_row)
        second_row = body.split('class="map-row"')[2].split("</div>")[0]
        self.assertIn("background: %s" % colours[TREBLE], second_row)
        empty_row = body.split('class="map-row"')[4].split("</div>")[0]       # channel 4: no bell
        self.assertIn("background: transparent", empty_row)
        self.assertIn(">no bell<", empty_row)

    def test_the_script_is_given_every_bells_colour(self):
        r = self.client.get(self.url)
        self.assertContains(r, 'id="bell-data"')
        colours, _src = bell_map.colours()
        for number, colour in colours.items():
            self.assertContains(r, colour)
        self.assertContains(r, "js/channel_map.js")

    def test_the_selected_choices_are_the_recorded_ones(self):
        body = self.client.get(self.url).content.decode()
        first_row = body.split('class="map-row"')[1].split("</div>")[0]
        self.assertIn('<option value="8" selected', first_row)
        self.assertIn('<option value="11" selected>', first_row)

    def test_the_page_explains_pico_nvm_push(self):
        r = self.client.get(self.url)
        self.assertNotContains(r, "does not change which pitch plays yet")
        self.assertContains(r, "Pico NVM")

    def test_two_heads_in_one_channel_are_shown_and_the_second_is_cleared_on_save(self):
        self.h13.channel = FIRST_CH
        self.h13.save()
        self.assertContains(self.client.get(self.url), "Head 13 is also recorded in channel 1")
        self.post(self.form())
        self.h13.refresh_from_db()
        self.assertIsNone(self.h13.channel)
        self.assertIsNone(self.h13.bell)
        self.h11.refresh_from_db()
        self.assertEqual(self.h11.channel, FIRST_CH)

    def test_other_methods_are_refused(self):
        self.assertEqual(self.client.put(self.url).status_code, 405)

    def test_a_save_from_outside_the_lan_is_refused(self):
        r = self.post(self.form(bell3=""), REMOTE_ADDR=NOT_LOCAL)
        self.assertEqual(r.status_code, 403)
        self.assertEqual(bell_on(THIRD_CH), SECOND_BELL)


class SaveTests(MappingBase):
    def test_a_bell_another_channel_has_is_swapped_in_the_view(self):
        # the script did not run: channel 1 now says bell 1, channel 2 still says bell 1
        r = self.post(self.form(bell1=str(TREBLE)))
        self.assertRedirects(r, self.url)
        self.assertEqual((bell_on(FIRST_CH), bell_on(SECOND_CH)), (TREBLE, TENOR))
        self.h11.refresh_from_db()
        self.h12.refresh_from_db()
        self.assertEqual((self.h11.bell, self.h12.bell), (TREBLE, TENOR))

    def test_a_swap_done_by_the_script_saves_the_same(self):
        self.post(self.form(bell1=str(TREBLE), bell2=str(TENOR)))
        self.assertEqual((bell_on(FIRST_CH), bell_on(SECOND_CH)), (TREBLE, TENOR))

    def test_a_head_another_channel_has_is_swapped_and_takes_its_channel_bell(self):
        self.post(self.form(head1="12"))
        self.h11.refresh_from_db()
        self.h12.refresh_from_db()
        self.assertEqual((self.h12.channel, self.h12.bell), (FIRST_CH, TENOR))
        self.assertEqual((self.h11.channel, self.h11.bell), (SECOND_CH, TREBLE))
        self.assertEqual(rows_of(FIRST_CH)[-1].bell, TENOR)       # the bells did not move

    def test_a_head_moved_to_a_free_channel_leaves_its_old_one_empty(self):
        self.post(self.form(head4="11"))
        self.h11.refresh_from_db()
        self.assertEqual(self.h11.channel, 4)
        self.assertIsNone(self.h11.bell)                           # channel 4 has no bell
        self.assertIsNone(CM.current().heads[FIRST_CH])

    def test_set_to_none(self):
        self.post(self.form(bell3="", head1=""))
        self.assertIsNone(bell_on(THIRD_CH))
        self.assertIsNone(rows_of(THIRD_CH)[-1].bell)
        self.h11.refresh_from_db()
        self.assertIsNone(self.h11.channel)
        self.assertIsNone(self.h11.bell)
        self.assertEqual(bell_on(FIRST_CH), TENOR)                 # the bell stays on the channel

    def test_the_bell_picked_for_an_empty_channel_goes_to_its_head(self):
        self.post(self.form(bell4="5", head4="13"))
        self.h13.refresh_from_db()
        self.assertEqual((self.h13.channel, self.h13.bell), (4, 5))

    def test_two_rows_picked_to_the_same_bell_are_refused_and_nothing_is_saved(self):
        before = ChannelMap.objects.count()
        r = self.post(self.form(bell4="5", bell5="5"))
        self.assertEqual(r.status_code, 400)
        self.assertContains(r, "Bell 5 is on channel 4 and channel 5", status_code=400)
        self.assertContains(r, "Nothing was saved", status_code=400)
        self.assertEqual(ChannelMap.objects.count(), before)

    def test_two_rows_picked_to_the_same_head_are_refused(self):
        r = self.post(self.form(head4="13", head5="13"))
        self.assertEqual(r.status_code, 400)
        self.h13.refresh_from_db()
        self.assertIsNone(self.h13.channel)

    def test_a_bell_or_head_that_does_not_exist_is_refused(self):
        self.assertEqual(self.post(self.form(bell4="9")).status_code, 400)
        self.assertEqual(self.post(self.form(bell4="x")).status_code, 400)
        self.assertEqual(self.post(self.form(head4="99")).status_code, 400)
        self.assertEqual(rows_of(4), [])

    def test_a_stale_form_is_refused_and_nothing_is_saved(self):
        data = self.form(bell4="5")
        self.post(self.form(bell5="6"))                            # somebody else saves first
        before = ChannelMap.objects.count()
        r = self.post(data)
        self.assertEqual(r.status_code, 409)
        self.assertContains(r, "The records changed since this page was opened", status_code=409)
        self.assertEqual(ChannelMap.objects.count(), before)
        self.assertIsNone(bell_on(4))

    def test_a_form_without_a_version_is_refused(self):
        data = self.form(bell4="5")
        del data[CM.VERSION_FIELD]
        self.assertEqual(self.post(data).status_code, 409)
        self.assertIsNone(bell_on(4))

    def test_a_head_edited_elsewhere_makes_the_form_stale_too(self):
        data = self.form(bell4="5")
        self.h13.channel = 6
        self.h13.save()
        self.assertEqual(self.post(data).status_code, 409)

    def test_saved_banner_and_nothing_changed(self):
        r = self.post(self.form(bell4="5"), follow=True)
        self.assertContains(r, "Saved.")
        r = self.post(self.form(), follow=True)
        self.assertContains(r, "Saved. Nothing had changed.")

    def test_history_rows_are_kept_and_only_changed_channels_get_a_new_one(self):
        before = {ch: len(rows_of(ch)) for ch in CM.CHANNELS}
        self.post(self.form(bell1=str(TREBLE)))                    # swaps channels 1 and 2
        after = {ch: len(rows_of(ch)) for ch in CM.CHANNELS}
        for ch in CM.CHANNELS:
            self.assertEqual(after[ch], before[ch] + (1 if ch in (FIRST_CH, SECOND_CH) else 0), ch)
        old = rows_of(FIRST_CH)[0]
        self.assertEqual((old.bell, old.valid_from), (TENOR, LONG_AGO))
        new = rows_of(FIRST_CH)[-1]
        self.assertEqual((new.src, new.bell, new.note), (CM.SRC, TREBLE, CM.MAP_NOTE))
        self.assertGreater(new.valid_from, LONG_AGO)
        mapper = ChannelMapper.from_db()
        at_old = int((LONG_AGO + timedelta(hours=1)).timestamp() * 1000)
        self.assertEqual(mapper.bell_for(CM.SRC, FIRST_CH, at_old), TENOR)     # strokes then
        self.assertEqual(mapper.bell_for(CM.SRC, FIRST_CH, None), TREBLE)      # strokes now
        self.assertEqual(mapper.bell_for("midi", FIRST_CH, None), TREBLE)      # USB MIDI uses the same rows

    def test_a_new_row_is_never_older_than_the_one_it_replaces(self):
        future = datetime.now(dt_timezone.utc) + timedelta(days=1)
        ChannelMap.objects.create(src=CM.SRC, ch=4, bell=5, valid_from=future)
        self.post(self.form(bell4="6"))
        self.assertEqual(rows_of(4)[-1].bell, 6)
        self.assertGreater(rows_of(4)[-1].valid_from, future)

    def test_capture_lookup_follows_the_change(self):
        self.assertEqual([h["label"] for h in capture.lookup(FIRST_CH)["heads"]], ["11"])
        self.post(self.form(head1="13"))                           # head 13 into channel 1, 11 bumped out
        self.assertEqual([h["label"] for h in capture.lookup(FIRST_CH)["heads"]], ["13"])
        self.assertEqual([h["label"] for h in capture.lookup(4)["heads"]], [])
        self.post(self.form(head4="11"))
        self.assertEqual([h["label"] for h in capture.lookup(4)["heads"]], ["11"])

    def test_every_save_pushes_the_map_even_when_no_bell_moved(self):
        with mock.patch("bells.channel_mapping.push_map_to_concentrator") as push:
            self.post(self.form(head4="13"))                       # a head moved, no bell did
            push.assert_called_once()
            self.post(self.form(bell1=str(TREBLE)))
        self.assertEqual(push.call_count, 2)
        pushed = push.call_args[0][0]
        self.assertEqual((pushed[FIRST_CH], pushed[SECOND_CH], pushed[THIRD_CH]), (TREBLE, TENOR, SECOND_BELL))
        self.assertEqual(set(pushed), set(CM.CHANNELS))

    def test_delay_ms_saves_validates_and_pushes_on_delay_only_change(self):
        # GET renders both slider and numeric delay inputs and no old placeholder warning
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "does not change which pitch plays yet")
        self.assertContains(r, 'class="delay-range"')
        self.assertContains(r, 'name="delay-1"')

        # Out-of-range delay is refused with 400, nothing saved
        bad = self.form()
        bad["delay-1"] = "2001"
        r = self.post(bad)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(rows_of(FIRST_CH)[-1].delay_ms, 0)

        # Non-integer delay is refused with 400
        bad2 = self.form()
        bad2["delay-2"] = "abc"
        r = self.post(bad2)
        self.assertEqual(r.status_code, 400)

        # Valid delay-only change saves new ChannelMap row and pushes to concentrator
        with mock.patch("bells.channel_mapping.push_map_to_concentrator", return_value=(True, None)) as push:
            data = self.form()
            data["delay-1"] = "175"
            r = self.post(data)
            self.assertEqual(r.status_code, 302)
        self.assertEqual(rows_of(FIRST_CH)[-1].delay_ms, 175)
        self.assertEqual(rows_of(FIRST_CH)[-1].bell, TENOR)
        push.assert_called_once()
        pushed_bells, pushed_delays = push.call_args[0]
        self.assertEqual(pushed_bells[FIRST_CH], TENOR)
        self.assertEqual(pushed_delays[FIRST_CH], 175)

    def test_push_map_to_concentrator_via_command_inbox(self):
        import json, os, tempfile
        from events import serialheads

        with tempfile.TemporaryDirectory() as td:
            sock_path = os.path.join(td, "cmd.sock")
            inbox = serialheads.CommandInbox(sock_path).open()
            try:
                ok, why = CM.push_map_to_concentrator(
                    {1: 8, 2: 1, 3: 2, 4: 3, 5: 4, 6: 5, 7: 6, 8: 7},
                    {1: 120, 2: 0, 3: 50, 4: 0, 5: 0, 6: 0, 7: 0, 8: 2000},
                    sock_path=sock_path,
                )
                self.assertTrue(ok, why)
                self.assertIsNone(why)
                lines = inbox.take()
                self.assertEqual(len(lines), 1)
                self.assertTrue(lines[0].endswith(b"\n"))
                doc = json.loads(lines[0].decode("utf-8"))
                self.assertEqual(doc, {
                    "cmd": "bellmap",
                    "map": [8, 1, 2, 3, 4, 5, 6, 7],
                    "delay_ms": [120, 0, 50, 0, 0, 0, 0, 2000],
                })
            finally:
                inbox.close()

            # Missing socket fails cleanly without raising
            ok, why = CM.push_map_to_concentrator({1: 8}, {1: 50}, sock_path=os.path.join(td, "gone.sock"))
            self.assertFalse(ok)
            self.assertTrue(why)

    def test_pico_readback_matches_and_differs_on_page(self):
        # Matching live heartbeat
        live_match = {
            "heartbeat": {"body": {"bm": [8, 1, 2, 4, 5, 6, 7, 8], "bd": [0] * 8}},
            "age_ms": 2000, "stale": False,
        }
        with mock.patch("events.serialingest.latest", return_value=live_match):
            r = self.client.get(self.url)
            self.assertContains(r, "matches saved map and delays")
            self.assertContains(r, "Pico: bell 8, 0 ms")

        # Differing live heartbeat
        live_diff = {
            "heartbeat": {"body": {"bm": [1, 2, 3, 4, 5, 6, 7, 8], "bd": [50, 0, 0, 0, 0, 0, 0, 0]}},
            "age_ms": 3000, "stale": False,
        }
        with mock.patch("events.serialingest.latest", return_value=live_diff):
            r = self.client.get(self.url)
            self.assertContains(r, "concentrator holds a different map or delay")
            self.assertContains(r, "Pico: bell 1, 50 ms")

        # No serial heartbeat
        with mock.patch("events.serialingest.latest", return_value=None):
            r = self.client.get(self.url)
            self.assertContains(r, "no serial heartbeat yet")


class ResolveSwapsTests(TestCase):
    def test_swap_free_move_and_refusal(self):
        old = {1: 8, 2: 1, 3: None}
        self.assertEqual(CM.resolve_swaps({1: 1, 2: 1, 3: None}, old), {1: 1, 2: 8, 3: None})
        self.assertEqual(CM.resolve_swaps({1: 5, 2: 1, 3: None}, old), {1: 5, 2: 1, 3: None})
        both = {1: 8, 2: 3, 3: 3}                                   # two changed to one value
        self.assertEqual(CM.resolve_swaps(both, old), both)
        with self.assertRaises(CM.MappingError):
            CM.validate(both, "bell", "Bell")


class BellsPageLayoutTests(MappingBase):
    """The Bells page without its old top table: bell details in the channel rows, colours in
    the bell pickers, two columns of four channels, and Save always pushing the map."""

    def rows_in(self, body):
        import re
        return re.findall(r'<div class="map-row">(.*?)\n    </div>', body, re.S)

    def test_the_top_information_table_is_gone(self):
        body = self.client.get(self.url).content.decode()
        self.assertNotIn("<table", body)
        self.assertNotIn("The eight bells, from 1 (treble)", body)
        self.assertIn("Which bell is on which channel", body)

    def test_each_row_shows_its_bells_cable_note_and_midi_note(self):
        cables = bell_map.cable_names()
        rows = self.rows_in(self.client.get(self.url).content.decode())
        self.assertEqual(len(rows), len(CM.CHANNELS))
        self.assertIn('class="cable">%s<' % cables[TENOR], rows[0])
        self.assertIn('class="pitch">F3, MIDI 53<', rows[0])
        self.assertIn('class="cable">%s<' % cables[TREBLE], rows[1])
        self.assertIn('class="pitch">F4, MIDI 65<', rows[1])
        self.assertIn('class="pitch"><', rows[3])                 # channel 4: no bell, no note

    def test_the_script_gets_every_bells_note_and_midi_note_to_follow_the_picker(self):
        import json, re
        body = self.client.get(self.url).content.decode()
        data = json.loads(re.search(r'<script id="bell-data" type="application/json">(.*?)<\/script>', body, re.S).group(1))
        for number, midi, name in bell_map.BELLS:
            self.assertEqual((data[str(number)]["note"], data[str(number)]["midi"]), (name, midi))
            self.assertIn(data[str(number)]["ink"], ("#000000", "#ffffff"))

    def test_the_bell_pickers_show_the_bell_colours(self):
        colours, _src = bell_map.colours()
        rows = self.rows_in(self.client.get(self.url).content.decode())
        for row in rows:
            picker = row.split('select class="bell-pick"')[1].split("</select>")[0]
            for number, _midi, _name in bell_map.BELLS:
                self.assertRegex(picker, r'<option value="%d"[^>]*style="background: %s; color: #(000000|ffffff)"'
                                 % (number, colours[number]))
        # the closed picker of channel 1 (tenor) carries the tenor's colour
        self.assertIn('style="background: %s; color: #000000"' % colours[TENOR],
                      rows[0].split('select class="bell-pick"')[1].split(">")[0])

    def test_text_on_each_bell_colour_is_readable(self):
        def lum(h):
            h = h.lstrip("#")
            rgb = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
            rgb = [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in rgb]
            return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]
        colours, _src = bell_map.colours()
        for number, colour in colours.items():
            ink = CM.ink_for(colour)
            a, b = sorted((lum(colour), lum(ink)), reverse=True)
            self.assertGreaterEqual((a + 0.05) / (b + 0.05), 4.5, "bell %d" % number)

    def test_channels_are_in_two_columns_of_four(self):
        import re
        body = self.client.get(self.url).content.decode()
        left = body.split('class="map-col map-col-left"')[1].split('class="map-col map-col-right"')[0]
        right = body.split('class="map-col map-col-right"')[1].split('id="swap-note"')[0]
        self.assertEqual(re.findall(r'Channel (\d)</span>', left), ["1", "2", "3", "4"])
        self.assertEqual(re.findall(r'Channel (\d)</span>', right), ["5", "6", "7", "8"])
        self.assertEqual(body.count('class="map-cols"'), 1)
        self.assertIn("grid-template-columns: 1fr 1fr", body)
        self.assertIn("@media (max-width: 80rem)", body)

    def test_save_with_nothing_changed_still_pushes_the_saved_map(self):
        with mock.patch("bells.channel_mapping.push_map_to_concentrator", return_value=(True, None)) as push:
            r = self.post(self.form(), follow=True)
        self.assertContains(r, "Saved. Nothing had changed.")
        push.assert_called_once()
        bells, delays = push.call_args[0]
        self.assertEqual((bells[FIRST_CH], bells[SECOND_CH], bells[THIRD_CH]), (TENOR, TREBLE, SECOND_BELL))
        self.assertEqual(set(delays), set(CM.CHANNELS))

    def test_a_refused_save_pushes_nothing(self):
        with mock.patch("bells.channel_mapping.push_map_to_concentrator") as push:
            data = self.form()
            data[CM.VERSION_FIELD] = "stale"
            self.assertEqual(self.post(data).status_code, 409)
            bad = self.form(bell1=str(TREBLE), bell2=str(TREBLE), bell3=str(TREBLE))
            self.assertEqual(self.post(bad).status_code, 400)
        push.assert_not_called()
