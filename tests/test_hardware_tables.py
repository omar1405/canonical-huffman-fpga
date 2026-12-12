from scripts.table_hex import decoder_entries, encoder_words


def test_hardware_tables_include_absent_symbols_and_empty_lengths():
    lengths = [2, 0, 1, 2]
    assert encoder_words(lengths, 8) == [0x202, 0, 0x100, 0x203]
    intervals, symbols = decoder_entries(lengths, 8)
    assert intervals[:3] == [(1, 0, 0, 1), (2, 2, 1, 2), (3, 0, 0, 0)]
    assert intervals[-1] == (8, 0, 0, 0)
    assert symbols == [2, 0, 3]
