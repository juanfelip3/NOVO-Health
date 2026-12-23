import uuid

from django.conf import settings
from django.contrib.auth.models import (
    AbstractBaseUser,
    BaseUserManager,
    PermissionsMixin,
)
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from .permissions_catalog import validate_permission_list


class UserManager(BaseUserManager):
    use_in_migrations = True

    @classmethod
    def normalize_email(cls, email: str) -> str:
        return (email or '').strip().lower()

    def _create_user(self, email: str, password: str | None, **extra_fields):
        normalized_email = self.normalize_email(email)
        if not normalized_email:
            raise ValueError('El correo electrónico es obligatorio.')
        user = self.model(email=normalized_email, **extra_fields)
        if password:
            user.set_password(password)
        else:
            user.set_unusable_password()
        user.save(using=self._db)
        return user

    def create_user(self, email: str, password: str | None = None, **extra_fields):
        extra_fields.setdefault('is_staff', False)
        extra_fields.setdefault('is_superuser', False)
        return self._create_user(email, password, **extra_fields)

    def create_superuser(self, email: str, password: str | None = None, **extra_fields):
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', True)
        extra_fields.setdefault('is_active', True)

        if extra_fields.get('is_staff') is not True:
            raise ValueError('El superusuario debe tener is_staff=True.')
        if extra_fields.get('is_superuser') is not True:
            raise ValueError('El superusuario debe tener is_superuser=True.')

        return self._create_user(email, password, **extra_fields)


class User(AbstractBaseUser, PermissionsMixin):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    email = models.EmailField(max_length=254, unique=True)
    full_name = models.CharField(max_length=150, blank=True, default='')
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    mfa_enabled = models.BooleanField(default=False)
    mfa_secret_encrypted = models.TextField(blank=True, default='')
    mfa_confirmed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = UserManager()

    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS: list[str] = []

    class Meta:
        db_table = 'app_user'
        ordering = ['email']

    def save(self, *args, **kwargs):
        if self.email:
            self.email = self.email.strip().lower()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return self.email


class Role(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='roles',
    )
    name = models.CharField(max_length=100)
    permissions = models.JSONField(default=list)
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'role'
        ordering = ['name']
        constraints = [
            models.UniqueConstraint(
                fields=['tenant', 'id'],
                name='uq_role_tenant_id',
            ),
            models.UniqueConstraint(
                fields=['tenant', 'name'],
                name='uq_role_tenant_name',
            ),
        ]

    def clean(self):
        super().clean()
        try:
            self.permissions = validate_permission_list(self.permissions)
        except (TypeError, ValueError) as exc:
            raise ValidationError({'permissions': str(exc)}) from exc

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f'{self.name} ({self.tenant.tax_id})'


class Membership(models.Model):
    class Status(models.TextChoices):
        ACTIVE = 'active', 'Activa'
        SUSPENDED = 'suspended', 'Suspendida'
        REVOKED = 'revoked', 'Revocada'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='memberships',
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='memberships',
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.ACTIVE,
    )
    valid_until = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'membership'
        ordering = ['tenant__legal_name', 'user__email']
        constraints = [
            models.UniqueConstraint(
                fields=['tenant', 'id'],
                name='uq_membership_tenant_id',
            ),
            models.UniqueConstraint(
                fields=['tenant', 'user'],
                name='uq_membership_tenant_user',
            ),
        ]

    def is_effective(self, at=None) -> bool:
        now = at or timezone.now()
        if self.status != self.Status.ACTIVE:
            return False
        if not self.user.is_active or not self.tenant.is_active:
            return False
        return not (self.valid_until is not None and self.valid_until <= now)

    def __str__(self) -> str:
        return f'{self.user.email} @ {self.tenant.legal_name}'


class MembershipGrant(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.ForeignKey(
        'tenants.Tenant',
        on_delete=models.PROTECT,
        related_name='membership_grants',
    )
    membership = models.ForeignKey(
        Membership,
        on_delete=models.PROTECT,
        related_name='grants',
    )
    role = models.ForeignKey(
        Role,
        on_delete=models.PROTECT,
        related_name='grants',
    )
    branch = models.ForeignKey(
        'tenants.Branch',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='membership_grants',
    )
    valid_from = models.DateTimeField(default=timezone.now)
    valid_until = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    granted_by = models.ForeignKey(
        Membership,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='granted_permissions',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'membership_grant'
        ordering = ['-created_at']
        indexes = [
            models.Index(
                fields=['tenant', 'membership', 'valid_from', 'valid_until'],
                name='idx_grant_tenant_mem_valid',
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['tenant', 'id'],
                name='uq_membership_grant_tenant_id',
            ),
            models.CheckConstraint(
                condition=Q(valid_until__isnull=True) | Q(valid_until__gt=F('valid_from')),
                name='ck_grant_valid_range',
            ),
            models.UniqueConstraint(
                fields=['tenant', 'membership', 'role', 'branch'],
                condition=Q(revoked_at__isnull=True) & Q(branch__isnull=False),
                name='uq_active_grant_branch',
            ),
            models.UniqueConstraint(
                fields=['tenant', 'membership', 'role'],
                condition=Q(revoked_at__isnull=True) & Q(branch__isnull=True),
                name='uq_active_grant_tenant_wide',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}

        if self.membership_id and self.membership.tenant_id != self.tenant_id:
            errors['membership'] = 'La membresía debe pertenecer al mismo tenant.'
        if self.role_id and self.role.tenant_id != self.tenant_id:
            errors['role'] = 'El rol debe pertenecer al mismo tenant.'
        if self.branch_id and self.branch.tenant_id != self.tenant_id:
            errors['branch'] = 'La sede debe pertenecer al mismo tenant.'
        if self.granted_by_id and self.granted_by.tenant_id != self.tenant_id:
            errors['granted_by'] = 'El actor otorgante debe pertenecer al mismo tenant.'
        if self.valid_until is not None and self.valid_from is not None and self.valid_until <= self.valid_from:
            errors['valid_until'] = 'La fecha de fin debe ser posterior a la fecha de inicio.'

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def is_effective(self, at=None) -> bool:
        now = at or timezone.now()
        if self.revoked_at is not None:
            return False
        if not self.role.active:
            return False
        if self.valid_from > now:
            return False
        if self.valid_until is not None and self.valid_until <= now:
            return False
        if self.branch_id is not None and not self.branch.is_active:
            return False
        return self.membership.is_effective(at=now)

    def revoke(self, at=None):
        if self.revoked_at is None:
            self.revoked_at = at or timezone.now()
            self.save(update_fields=['revoked_at', 'updated_at'])

    def __str__(self) -> str:
        scope = self.branch.name if self.branch_id else 'Toda la institución'
        return f'{self.membership.user.email} -> {self.role.name} ({scope})'
