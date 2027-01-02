"""Conservative automatic selection for the Windows default microphone and VB-CABLE.

No Windows defaults are changed.  The Windows MME mapper follows the default
multimedia capture endpoint when opened; monitor the Core Audio endpoint ID and
reopen the stream after that endpoint changes.
"""


def default_microphone():
    from pycaw.pycaw import AudioUtilities
    device = AudioUtilities.CreateDevice(AudioUtilities.GetMicrophone())
    if not device or not device.id or not device.FriendlyName:
        raise RuntimeError('مايك Windows الافتراضي غير متاح / Windows default microphone is unavailable')
    name = str(device.FriendlyName)
    if any(tag in name.casefold() for tag in ('vb-audio', 'cable output', 'virtual cable')):
        raise RuntimeError('المايك الافتراضي كابل افتراضي؛ اختر مايك حقيقياً في Windows / Windows default microphone is a virtual cable; choose a physical microphone in Windows')
    return str(device.id), name


def find_devices(devices, hosts, *, need_cable=True):
    """Return the MME mapper and an unambiguous VB-CABLE playback endpoint."""
    mme = [i for i, host in enumerate(hosts) if host['name'].casefold() == 'mme']
    if len(mme) != 1:
        raise RuntimeError('صوت Windows MME غير متاح / Windows MME audio is unavailable')
    host_index = mme[0]
    inputs = [i for i, d in enumerate(devices) if d['hostapi'] == host_index and
              d['max_input_channels'] > 0 and 'sound mapper' in d['name'].casefold()]
    if len(inputs) != 1:
        raise RuntimeError('تعذر إيجاد مايك Windows الافتراضي؛ أعد تشغيل التطبيق / Windows default microphone mapper is unavailable; restart the app after changing devices')
    if not need_cable:
        return inputs[0], None
    outputs = [i for i, d in enumerate(devices) if d['hostapi'] == host_index and
               d['max_output_channels'] > 0 and 'cable input' in d['name'].casefold()]
    if len(outputs) != 1:
        raise RuntimeError('تعذر تحديد VB-CABLE؛ ثبّته وأعد تشغيل التطبيق / VB-CABLE playback endpoint was not found or is ambiguous; install one VB-CABLE and restart the app')
    return inputs[0], outputs[0]


def resolve_devices(*, need_cable=True):
    import sounddevice
    endpoint_id, name = default_microphone()
    microphone, cable = find_devices(sounddevice.query_devices(), sounddevice.query_hostapis(), need_cable=need_cable)
    return endpoint_id, name, microphone, cable
