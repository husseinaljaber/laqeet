/// What the market asks for, from the last 6 months of ads.
class Pulse {
  Pulse.fromJson(Map<String, dynamic> j)
      : total = (j['total'] as num?)?.toInt() ?? 0,
        openNow = (j['open_now'] as num?)?.toInt() ?? 0,
        remoteOpen = (j['remote_open'] as num?)?.toInt() ?? 0,
        paceDay = (j['pace_day'] as num?)?.toInt(),
        fields = _list(j['fields'], (m) => PulseField('${m['code']}', '${m['label']}', (m['change'] as num?)?.toInt(),
            ((m['series'] as List?) ?? const []).map((x) => (x as num).toInt()).toList())),
        titles = _list(j['titles'], (m) => PulseCount('${m['title']}', (m['count'] as num).toInt())),
        cities = _list(j['cities'], (m) => PulseCount('${m['city']}', (m['count'] as num).toInt())),
        education = _list(j['education'], (m) => PulseCount('${m['label']}', (m['count'] as num).toInt())),
        experience = {
          for (final e in ((j['experience'] as Map?) ?? const {}).entries) '${e.key}': (e.value as num).toInt(),
        };

  final int total, openNow, remoteOpen;
  final int? paceDay;
  final List<PulseField> fields;
  final List<PulseCount> titles, cities, education;
  final Map<String, int> experience;

  static List<T> _list<T>(Object? v, T Function(Map m) f) => (v as List? ?? const []).whereType<Map>().map(f).toList();
}

class PulseField {
  const PulseField(this.code, this.label, this.change, this.series);
  final String code, label;
  final int? change;
  final List<int> series;
  int get total => series.fold(0, (a, b) => a + b);
}

class PulseCount {
  const PulseCount(this.label, this.count);
  final String label;
  final int count;
}
