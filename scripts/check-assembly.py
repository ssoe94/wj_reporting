"""Assembly API checks on disposable SQLite, without project settings or .env."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
from django.conf import settings
urlpatterns = []

settings.configure(
    SECRET_KEY='isolated-assembly-checks',
    INSTALLED_APPS=['django.contrib.auth', 'django.contrib.contenttypes', 'rest_framework', 'assembly'],
    DATABASES={'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}},
    DEFAULT_AUTO_FIELD='django.db.models.BigAutoField', USE_TZ=True,
    ALLOWED_HOSTS=['testserver'], ROOT_URLCONF=__name__,
    REST_FRAMEWORK={
        'DEFAULT_AUTHENTICATION_CLASSES': [],
        'DEFAULT_FILTER_BACKENDS': ['django_filters.rest_framework.DjangoFilterBackend',
                                    'rest_framework.filters.SearchFilter', 'rest_framework.filters.OrderingFilter'],
        'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.PageNumberPagination', 'PAGE_SIZE': 100,
    },
)
import django
django.setup()
from django.test.runner import DiscoverRunner
raise SystemExit(DiscoverRunner(verbosity=2).run_tests(sys.argv[1:] or ['assembly.test_performance', 'assembly.test_record_insights', 'assembly.test_page_kpis']))
