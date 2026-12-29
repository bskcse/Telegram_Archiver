from telegram_archiver.utils import dialog_folder, human_size, media_filename, safe_filename


def test_windows_filenames_are_safe_and_keep_extension():
    assert safe_filename('CON') == '_CON'
    assert safe_filename('a<b>:"c?.pdf') == 'a_b___c_.pdf'
    assert safe_filename('  ...  ', fallback='plik.bin') == 'plik.bin'
    assert len(safe_filename('x' * 500 + '.epub')) == 140
    assert safe_filename('x' * 500 + '.epub').endswith('.epub')


def test_media_and_dialog_names_contain_stable_ids():
    assert media_filename(12, 'book.epub') == '12 - book.epub'
    assert '[-10042]' in dialog_folder('Książki', -10042)
    assert human_size(1024) == '1.0 KB'
    assert human_size(None) == '—'
