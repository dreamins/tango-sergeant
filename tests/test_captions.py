"""tango ref captions: a lesson's speech as plain text."""

from tango_sergeant.fetch import vtt_lines

VTT = """WEBVTT
Kind: captions
Language: en

00:00:00.400 --> 00:00:03.110 align:start position:0%
There are two classic ways to start your tango,&nbsp;&nbsp;

00:00:03.110 --> 00:00:03.120 align:start position:0%
There are two classic ways to start your tango,&nbsp;&nbsp;
 

00:01:02.000 --> 00:01:05.000
the<00:01:02.500><c> leader</c><00:01:03.000><c> steps</c> back
"""


def test_captions_become_timestamped_lines_without_repeats_or_tags():
    assert vtt_lines(VTT) == [
        "[0:00] There are two classic ways to start your tango,",
        "[1:02] the leader steps back",
    ]


def test_hours_count_in_the_minutes():
    assert vtt_lines("01:02:03.000 --> 01:02:04.000\nlate\n") == ["[62:03] late"]
