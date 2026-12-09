from django import forms

from .models import Head, HeadReading

RADIOS = ("stage", "boot", "green_out", "strokes", "result")


class HeadForm(forms.ModelForm):
    class Meta:
        model = Head
        fields = ["label", "laser_side", "yellow_led", "monitoring_side",
                  "channel", "bell", "note"]
        widgets = {"label": forms.TextInput(attrs={"inputmode": "numeric",
                                                   "autocomplete": "off"})}

    def clean_label(self):
        return self.cleaned_data["label"].strip()


class ReadingForm(forms.ModelForm):
    class Meta:
        model = HeadReading
        fields = ["taken_at", "stage", "channel", "boot", "boot_ma", "drive_pct",
                  "laser_ma", "green_out", "strokes", "pt_v_lit", "pt_v_dark",
                  "threshold", "result", "note"]
        widgets = dict({name: forms.RadioSelect for name in RADIOS},
                       taken_at=forms.DateTimeInput(attrs={"type": "datetime-local"},
                                                    format="%Y-%m-%dT%H:%M"))


class RecordsFileForm(forms.Form):
    file = forms.FileField(label="head records file (sandbells-heads-….json)")
