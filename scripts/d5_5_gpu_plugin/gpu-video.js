// Complete local video buffers permit seeking even on static hosts without Range.
for (const video of document.querySelectorAll('video')) {
  const source = video.querySelector('source');
  if (!source) continue;
  const url = source.src;
  source.remove();
  video.preload = 'none';
  video.load();
  fetch(url, {cache: 'force-cache'})
    .then(response => {
      if (!response.ok) throw new Error('video download failed');
      return response.blob();
    })
    .then(blob => {
      const position = video.currentTime;
      const resume = !video.paused;
      video.addEventListener('loadedmetadata', () => {
        video.currentTime = Math.min(position, video.duration);
        video.dataset.seekReady = 'true';
        if (resume) video.play().catch(() => {});
      }, {once: true});
      video.src = URL.createObjectURL(blob);
      video.load();
    })
    .catch(() => {
      const message = document.createElement('p');
      message.setAttribute('role', 'status');
      message.textContent = '视频完整加载失败，请刷新后重试。';
      video.parentElement.append(message);
    });
}
