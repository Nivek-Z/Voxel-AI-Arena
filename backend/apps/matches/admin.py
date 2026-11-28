from django.contrib import admin
from .models import BenchmarkEntry, LeaderboardSnapshot, Match, MatchParticipant, TournamentRun

admin.site.register(BenchmarkEntry)
admin.site.register(TournamentRun)
admin.site.register(Match)
admin.site.register(MatchParticipant)
admin.site.register(LeaderboardSnapshot)
