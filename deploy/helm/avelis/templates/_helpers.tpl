{{- define "avelis.name" -}}
{{- .Release.Name -}}
{{- end }}

{{- define "avelis.labels" -}}
app.kubernetes.io/name: avelis
app.kubernetes.io/instance: {{ .Release.Name | quote }}
{{- end }}

{{- define "avelis.image" -}}
{{ printf "%s:%s" .Values.image.repository (default .Chart.AppVersion .Values.image.tag) | quote }}
{{- end }}

{{- define "avelis.secret" -}}
{{ default (include "avelis.name" .) .Values.existingSecret }}
{{- end }}

{{- define "avelis.account" -}}
{{ default (ternary (include "avelis.name" .) "default" .Values.serviceAccount.create) .Values.serviceAccount.name }}
{{- end }}

{{/* 配置与凭据须在首次安装的迁移 Job 之前存在；回滚时恢复对应版本。 */}}
{{- define "avelis.prerequisite" -}}
"helm.sh/hook": pre-install,pre-upgrade,pre-rollback
"helm.sh/hook-weight": "-10"
"helm.sh/hook-delete-policy": before-hook-creation
{{- end }}

{{- define "avelis.pod" -}}
securityContext:
  runAsNonRoot: true
  runAsUser: 10001
  runAsGroup: 10001
  fsGroup: 10001
  seccompProfile:
    type: RuntimeDefault
volumes:
  - name: config
    configMap:
      name: {{ include "avelis.name" . }}
  - name: tmp
    emptyDir: {}
  - name: skills
    {{- if eq .Values.skills.storage "local" }}
    persistentVolumeClaim:
      claimName: {{ required "skills.storage=local requires skills.persistence.existingClaim (ReadWriteMany)" .Values.skills.persistence.existingClaim | quote }}
    {{- else if eq .Values.skills.storage "s3" }}
    emptyDir: {}
    {{- else }}
    {{- fail "skills.storage must be local (ReadWriteMany PVC) or s3 (bucket)" }}
    {{- end }}
{{- end }}

{{- define "avelis.container" -}}
image: {{ include "avelis.image" . }}
imagePullPolicy: {{ .Values.image.pullPolicy }}
securityContext:
  readOnlyRootFilesystem: true
  allowPrivilegeEscalation: false
  capabilities:
    drop: ["ALL"]
volumeMounts:
  - name: config
    mountPath: /etc/avelis
    readOnly: true
  - name: tmp
    mountPath: /tmp
  - name: skills
    mountPath: /var/lib/avelis/skills
{{- end }}

{{- define "avelis.env" -}}
{{- range $key := list "AVELIS_DATABASE_URL" "AVELIS_REDIS_URL" "AVELIS_SECRET" }}
- name: {{ $key }}
  valueFrom:
    secretKeyRef:
      name: {{ include "avelis.secret" $ | quote }}
      key: {{ $key }}
{{- end }}
- name: AVELIS_CONFIG
  value: "/etc/avelis/avelis.toml"
- name: AVELIS_ENV_FILE
  value: "/nonexistent"
- name: AVELIS_SKILLS_DIR
  value: "/var/lib/avelis/skills"
- name: AVELIS_SKILLS_STORAGE
  value: {{ .Values.skills.storage | quote }}
{{- if eq .Values.skills.storage "s3" }}
{{- range $key := list "AVELIS_SKILLS_S3_ACCESS_KEY" "AVELIS_SKILLS_S3_SECRET_KEY" }}
- name: {{ $key }}
  valueFrom:
    secretKeyRef:
      name: {{ include "avelis.secret" $ | quote }}
      key: {{ $key }}
      optional: true
{{- end }}
- name: AVELIS_SKILLS_S3_BUCKET
  value: {{ required "skills.storage=s3 requires skills.s3.bucket" .Values.skills.s3.bucket | quote }}
- name: AVELIS_SKILLS_S3_PREFIX
  value: {{ .Values.skills.s3.prefix | quote }}
- name: AVELIS_SKILLS_S3_REGION
  value: {{ .Values.skills.s3.region | quote }}
- name: AVELIS_SKILLS_S3_ENDPOINT
  value: {{ .Values.skills.s3.endpoint | quote }}
{{- end }}
{{- end }}

{{- define "avelis.checksums" -}}
checksum/config: {{ .Values.config | sha256sum }}
{{- if not .Values.existingSecret }}
checksum/secret: {{ .Values.secrets | toJson | sha256sum }}
{{- end }}
{{- end }}
