"""rtbolidozor_backend URL Configuration

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/2.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from urllib.parse import quote

from allauth.socialaccount.providers.github.views import oauth2_callback
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.http import HttpResponseRedirect
from django.urls import include, path, re_path
from django.views.generic import RedirectView
from rest_framework import routers
from drf_spectacular.views import SpectacularAPIView, SpectacularRedocView, SpectacularSwaggerView

from . import accounts, mark_pages, portal, views


# router = routers.DefaultRouter()
# router.register(r'observatories', views.ObservatoryViewSet)
# router.register(r'stations', views.StationViewSet)
# router.register(r'snapshots/<str:timestamp_str>', views.SnapshotViewSet)

def moved(request, rest='', to=''):
    """Pages of Django used to be at several addresses; the method stays, so that open forms still work."""
    query = request.META.get('QUERY_STRING')
    return HttpResponseRedirect(f'/portal/{to}{quote(rest)}{"?" if query else ""}{query}', preserve_request=True)


# Everything that Django draws for people. The API and the addresses of the stations stay outside.
portal_urls = [
    path('', RedirectView.as_view(url='/portal/data/multibolids/'), name='portal'),
    path('data/<str:name>/', portal.table, name='data'),
    path('multibolid/<uuid:pk>/', portal.multibolid, name='multibolid'),
    path('multibolid/<uuid:pk>/report/', portal.multibolid_report, name='multibolid_report'),
    path('tasks/', portal.jobs_page, name='tasks'),
    path('tasks/live/', portal.live, name='tasks_live'),
    path('tasks/start/<str:name>/', portal.start, name='tasks_start'),
    path('tasks/stop/', portal.stop, name='tasks_stop'),
    path('tasks/retry/', portal.retry, name='tasks_retry'),
    path('tasks/detail/<str:pk>/', portal.task, name='task'),
    path('tasks/log/<str:pk>/', portal.task_log, name='task_log'),
    path('marks/', mark_pages.next_picture, name='marks'),
    path('marks/<int:pk>/', mark_pages.mark, name='marks_event'),
    path('marks/<int:pk>/picture/', mark_pages.picture, name='marks_picture'),
    path('marks/result/<int:pk>/', mark_pages.result, name='marks_result'),
    path('marks/result/<int:pk>/judge/', mark_pages.judge, name='marks_judge'),
    path('admin/', admin.site.urls),
    path('account/', accounts.home, name='account'),
    path('account/login/', RedirectView.as_view(pattern_name='account', query_string=True), name='account_login'),
    path('account/settings/', accounts.email_settings, name='account_settings'),
    path('account/station/<str:identifier>/', accounts.station, name='account_station'),
    path('account/unsubscribe/<str:token>/', accounts.unsubscribe, name='account_unsubscribe'),
    path('account/', include('allauth.urls')),
]

urlpatterns = [
    path('event/', views.realtime_event, name="event"),
    path('portal/', include(portal_urls)),

    # Registered at GitHub. It has the name that allauth looks for, and the last address with a name is the one used.
    path('account/github/login/callback/', oauth2_callback, name='github_callback'),
    # Mail programs send a POST here themselves and may not follow a redirect
    path('account/unsubscribe/<str:token>/', accounts.unsubscribe),
    re_path('^(?P<to>admin|account)/?$', lambda request, to: moved(request, to=f'{to}/')),
    path('admin/<path:rest>', moved, {'to': 'admin/'}),
    path('account/<path:rest>', moved, {'to': 'account/'}),
    path('internal/data/<path:rest>', moved, {'to': 'data/'}),
    re_path('^internal(?:/.*)?$', RedirectView.as_view(url='/portal/tasks/')),

    path('api/schema/', SpectacularAPIView.as_view(), name='schema'),
    path('api/', SpectacularSwaggerView.as_view(url_name='schema'), name='swagger-ui'),
    path('api/redoc/', SpectacularRedocView.as_view(url_name='schema'), name='redoc'),

    path('api/v1/', include('djoser.urls')),
    path('api/v1/', include('djoser.urls.authtoken')),
    path('api/v1/event/', views.realtime_event),
    path('api/v1/observatories/', views.ObservatoryList.as_view()),
    path('api/v1/observatory/<str:identifier>/', views.ObservatoryDetail.as_view()),
    path('api/v1/observatory/<str:identifier>/stations/', views.ObservatoryStations.as_view()),
    path('api/v1/stations/', views.StationList.as_view()),
    path('api/v1/station/<str:identifier>/', views.StationDetail.as_view()),
    path('api/v1/snapshots/<str:timestamp_str>/', views.SnapshotListAtTime.as_view()),
    path('api/v1/multiStationEvent/', views.MultiStationEventViewSet.as_view()),
    path('api/v1/events/', views.EventListView.as_view()),
    path('api/v1/metadata/<str:kind>/<str:identifier>/', views.MetadataView.as_view()),
    path('api/v1/fits/', views.fits_proxy),
    path('api/v1/timeStatistics/', views.TimeStatisticsList.as_view()),
    path('api/v1/gmnMatch/', views.GmnMatchList.as_view()),
    path('api/v1/gmnMatch.csv', views.gmn_matches_csv),
    path('api/v1/stats/', views.StatsView.as_view()),

] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT) + static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
