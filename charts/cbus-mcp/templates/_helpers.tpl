{{- define "cbus-mcp.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{/* Selector labels: only `app`, which is what the BGP/Service selectors match. */}}
{{- define "cbus-mcp.selectorLabels" -}}
app: {{ include "cbus-mcp.name" . }}
{{- end -}}

{{- define "cbus-mcp.labels" -}}
{{ include "cbus-mcp.selectorLabels" . }}
app.kubernetes.io/name: {{ include "cbus-mcp.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" }}
{{- end -}}

{{- define "cbus-mcp.image" -}}
{{- printf "%s:%s" .Values.image.repository (default (printf "v%s" .Chart.AppVersion) .Values.image.tag) -}}
{{- end -}}
