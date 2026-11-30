import asyncio
import shutil
from unittest.mock import patch

import pytest
from services.instagram_service import InstagramService
from services.ffmpeg_service import FFmpegService


@pytest.mark.asyncio
async def test_aac_disguised_as_mp3_is_converted(tmp_path):
    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
        pytest.skip('FFmpeg tools are required for the real conversion check')
    source = tmp_path / 'source.m4a'
    ffmpeg = FFmpegService()
    ok, _ = await ffmpeg._run_command([
        'ffmpeg', '-y', '-f', 'lavfi', '-i', 'sine=frequency=440:duration=0.1',
        '-c:a', 'aac', str(source),
    ], timeout=10)
    assert ok
    service = InstagramService(tmp_path / 'media')
    job = tmp_path / 'job'
    job.mkdir()
    async def copy_source(url, path, **kwargs):
        shutil.copyfile(source, path)
        return True
    with patch.object(service, 'download_file', copy_source):
        ok, path, _, error = await service.download_instagram_audio(
            {'id': '123', 'audio_url': 'https://example.test/audio', 'title': 'Test', 'artist': 'Artist'}, job)
    assert ok, error
    info = await ffmpeg.probe_media(path)
    assert any(s.get('codec_name') == 'mp3' for s in info['streams'])


@pytest.mark.asyncio
async def test_invalid_instagram_identifiers_never_reach_extractor(tmp_path):
    service = InstagramService(tmp_path)
    with patch.object(service, '_fetch_audio_via_api') as api:
        assert not (await service.get_instagram_audio('../../secret'))[0]
        api.assert_not_called()
    assert not (await service.get_instagram_profile('..'))[0]
