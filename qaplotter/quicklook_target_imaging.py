
import os
import warnings
import numpy as np
from glob import glob
import plotly.graph_objects as go
import plotly.express as px
import astropy.units as u
from astropy.stats import sigma_clip, mad_std
from pandas import DataFrame

from spectral_cube import SpectralCube
from spectral_cube.utils import StokesWarning


def make_quicklook_figures(foldername, output_foldername, suffix='image'):
    '''
    A single quicklook imaging folder can contain both continuum and
    spectral line images (e.g., continuum SPWs alongside HI/OH/Hnalpha
    line SPWs). Continuum and line images are handled separately -- each
    type gets its own per-target figures and noise summaries -- since
    they need different figure layouts (facet grid vs. channel animation).
    '''

    if not os.path.exists(output_foldername):
        os.mkdir(output_foldername)

    data_dict_bytype = load_quicklook_images(foldername, suffix=suffix)

    # Only tag target names with the data type when both continuum and line
    # data are present. This keeps names unchanged for the common case of a
    # folder with just one type of data.
    active_types = [type_tag for type_tag in ('continuum', 'lines')
                    if len(data_dict_bytype[type_tag]) > 0]
    tag_targets = len(active_types) > 1

    targetname_dict = {}
    summary_filenames = []

    for type_tag in active_types:

        data_dict = data_dict_bytype[type_tag]
        is_line = type_tag == 'lines'

        for target in data_dict:

            target_dict = data_dict[target]

            if is_line:
                fig = make_quicklook_lines_figure(target_dict, target)
            else:
                fig = make_quicklook_continuum_figure(target_dict, target)

            out_html_name = f"quicklook-{target}-{type_tag}-plotly_interactive.html"
            if is_line:
                # Fill the iframe so the panels and channel slider are visible
                # together. 20px allows for the page body margin.
                fig.write_html(f"{output_foldername}/{out_html_name}",
                               default_height='calc(100vh - 20px)',
                               default_width='100%',
                               config={'responsive': True})
            else:
                fig.write_html(f"{output_foldername}/{out_html_name}")

            target_key = f"{target}_{type_tag}" if tag_targets else target
            targetname_dict[target_key] = out_html_name

        if is_line:
            fig_summ1, fig_summ2, df, df_outliers = \
                make_quicklook_lines_noise_summary(data_dict)
        else:
            fig_summ1, fig_summ2, df, df_outliers = \
                make_quicklook_continuum_noise_summary(data_dict)

        out_html_name1 = f"quicklook-{type_tag}-summary-spw-plotly_interactive.html"
        fig_summ1.write_html(f"{output_foldername}/{out_html_name1}")

        out_html_name2 = f"quicklook-{type_tag}-summary-field-plotly_interactive.html"
        fig_summ2.write_html(f"{output_foldername}/{out_html_name2}")

        out_html_outliername1 = f"quicklook-{type_tag}-summary-outliers.html"
        with open(f"{output_foldername}/{out_html_outliername1}", 'w') as fo:
            df_outliers.to_html(fo)

        summary_filenames.extend([out_html_outliername1,
                                  out_html_name1,
                                  out_html_name2])

    return targetname_dict, summary_filenames


def load_quicklook_images(foldername, suffix='image'):
    '''
    Split by data type (continuum vs. spectral line), target, and SPW.

    The image type is identified from the filename tag (the name format is
    quicklook-FIELD-spwNUM-LINE/CONT-MSNAME): images tagged "continuum" are
    continuum images, everything else (e.g. "HI", "H166a", "OH1667") is a
    spectral line image. A single folder can contain both.

    Returns
    -------
    data_dict : dict
        ``data_dict[type_tag][target][spw_label] = [line, cubename]``, where
        ``type_tag`` is one of "continuum" or "lines".
    '''

    # Gather the requested files:
    all_cubenames = glob(f"{foldername}/*{suffix}")

    # Optionally could be FITS files instead. Check if no cubes are found in CASA format
    if len(all_cubenames) == 0:
        all_cubenames = glob(f"{foldername}/*{suffix}.fits")

    # The name format is quicklook-FIELD-spwNUM-LINE/CONT-MSNAME
    target_names = list(set([cubename.split('-')[1] for cubename in all_cubenames]))

    data_dict = {'continuum': {}, 'lines': {}}

    for jj, target in enumerate(target_names):

        target_cubenames = [cubename for cubename in all_cubenames if f'{target}-' in cubename]

        # spw_nums = [int(cubename.split('-')[2][3:]) for cubename in target_cubenames]
        spw_nums = [cubename.split('-')[2][3:] for cubename in target_cubenames]
        line_names = [cubename.split('-')[3] for cubename in target_cubenames]

        # SPWs aren't unique b/c we have the 1665 and 1667 lines in the same SPW.
        # So we'll label with strings and iterate through multiples for keys.

        for ii, (spw, line, cubename) in enumerate(zip(spw_nums, line_names, target_cubenames)):

            type_tag = 'continuum' if line.lower() == 'continuum' else 'lines'

            this_target_dict = data_dict[type_tag].setdefault(target, {})

            # Make dict label
            current_keys = list(this_target_dict.keys())
            i = 0
            while True:
                spw_label = f"{spw}_{i}"
                if spw_label in current_keys:
                    i += 1
                else:
                    break

            this_target_dict[spw_label] = [line, cubename]

    return data_dict


def read_data(cubename):

    with warnings.catch_warnings():
        warnings.simplefilter(action='ignore', category=StokesWarning)

        file_format = 'fits' if cubename.endswith('fits') else 'casa'

        try:
            this_cube = SpectralCube.read(cubename, format=file_format)
        except (ValueError, OSError) as err:
            print(f"{cubename} encountered error")
            print(f"{err}")

            return None

    # If an actual spectral line cube, change to VRAD
    if this_cube.shape[0] > 1:
        this_cube = this_cube.with_spectral_unit(u.m / u.s, velocity_convention='radio')

    return this_cube


def make_quicklook_continuum_figure(data_dict, target_name):
    '''
    One figure w/ N_SPW panels for each target.
    '''

    # Key are in form of SPW_i, where i is the ith line in that spw.
    spw_keys = np.array(list(data_dict.keys()))

    # spw_order = np.argsort([int(key.split("_")[0]) for key in spw_keys])
    spw_order = np.argsort([key.split("_")[0] for key in spw_keys])

    spw_keys_ordered = spw_keys[spw_order]

    # Handle the odd case where array shapes are not equal
    # Load the cubes in to get the shapes
    shape_dict = {}
    for key in spw_keys_ordered:
        this_cube = read_data(data_dict[key][1])
        if this_cube is None:
            continue

        shape_dict[key] = this_cube.shape
        del this_cube

    max_shape_key = max(shape_dict, key=lambda key: shape_dict[key][2])
    max_shape = shape_dict[max_shape_key]

    data_array = []
    data_info = {}
    data_info_dynrange = {}
    valid_data = {}

    for key in spw_keys_ordered:

        # Load the cube in.
        this_cube = read_data(data_dict[key][1])
        if this_cube is None:
            valid_data[key] = False
        else:
            valid_data[key] = True

        try:
            this_data = this_cube.with_fill_value(0.).unitless_filled_data[:]
        except ValueError:
            valid_data[key] = False
            continue

        freq0 = (this_cube.header['CRVAL3'] * u.Unit(this_cube.header['CUNIT3'])).to(u.GHz)
        del_freq = (this_cube.header['CDELT3'] * u.Unit(this_cube.header['CUNIT3'])).to(u.GHz)

        data_unit = this_cube.unit

        del this_cube

        if this_data.shape != max_shape:
            new_data = np.zeros(max_shape, dtype=this_data.dtype)

            data_slice = tuple([slice(0, shape_i) for shape_i in this_data.shape])

            new_data[data_slice] = this_data

            data_array.append(new_data.squeeze())

        else:
            data_array.append(this_data.squeeze())

        # Estimate the noise. This is a ROUGH estimate only.
        rms_approx = mad_std(sigma_clip(this_data[np.nonzero(this_data)], sigma=3.)) * data_unit
        rms_approx = np.round(rms_approx.to(u.mJy / u.beam), 2)

        data_info[key] = [rms_approx, freq0, del_freq]

    data = np.stack(data_array, axis=-1)

    low_val, high_val = np.nanpercentile(data[np.nonzero(data)], [0.01, 99.99])

    facet_col_wrap = 5

    # The 2-line annotation above each panel (SPW/freq range, rms) needs a
    # row gap large enough not to overlap the row above. Keep the column
    # gap minimal since there's no text between panels horizontally.
    facet_col_spacing = 0.01
    facet_row_spacing = 0.07

    fig = px.imshow(data, facet_col=-1, facet_col_wrap=facet_col_wrap,
                    facet_col_spacing=facet_col_spacing,
                    facet_row_spacing=facet_row_spacing, origin='lower',
                    color_continuous_scale='gray_r',
                    range_color=[low_val, high_val],
                    binary_string=True, binary_compression_level=5)

    # Loop through cubes to extract the freq range from the headers
    # then include in the titles.
    # NOTE: the ordering is backwards by row and column... so the labels cannot
    # be given in the SPW order matching the data. Everything below is dealing with
    # this non-numpy axis ordering in plotly.

    ncols = facet_col_wrap
    nrows = (
        data.shape[-1] // ncols + 1
        if data.shape[-1] % ncols
        else data.shape[-1] // ncols
    )

    fig_order = np.arange(ncols * nrows)[::-1].reshape((nrows, ncols))[:, ::-1]
    # This matches the ordering in the subplots
    oned_order = fig_order.ravel()
    # Except that it includes >data.shape[-1] values that we first need to clip out.
    oned_order = oned_order[oned_order < data.shape[-1]]

    spw_keys_ordered = [spw for spw in spw_keys_ordered if valid_data[spw]]

    # These should now be the same shape
    assert len(oned_order) == len(spw_keys_ordered)


    for index in range(data.shape[-1]):

        # Get position in data from the 1D ordering
        idx = oned_order[index]

        # Get the corresponding SPW to that idx in the data
        spw_label = spw_keys_ordered[idx]

        spw = spw_label.split("_")[0]

        rms_approx, freq0, del_freq = data_info[spw_label]

        freq_min = np.round(freq0 - del_freq * 0.5, 2).value
        freq_max = np.round(freq0 + del_freq * 0.5, 2).value

        fig.layout.annotations[index]['text'] = f"SPW {spw} ({freq_min}-{freq_max} GHz)<br>rms={rms_approx.value:.2f} {rms_approx.unit}"

    # Give each row enough vertical room for its panel image plus the
    # 2-line annotation above it, and scale the total figure height with
    # the number of rows so more rows don't just squeeze existing ones.
    # The extra margin covers the top row's annotation, which would
    # otherwise overlap the figure title.
    fig.update_layout(autosize=True,
                      height=240 * nrows + 240,)

    fig.update_layout(
        title=target_name,
        margin=dict(t=140, pad=4),
        font=dict(family="Courier New, monospace",
                  size=15,
                  color="#7f7f7f")
    )

    return fig


def make_quicklook_lines_figure(data_dict, target_name):
    '''
    One figure animated along the spectral axis w/ N_SPW panels for each target.

    Note that we assume that the spectral axis is the same in all SPWs.
    '''

    # Key are in form of SPW_i, where i is the ith line in that spw.
    spw_keys = np.array(list(data_dict.keys()))
    line_names = np.array([data_dict[key][0] for key in data_dict])

    spw_order = np.argsort([int(key.split("_")[0]) for key in spw_keys])

    spw_keys_ordered = spw_keys[spw_order]

    # Handle the odd case where array shapes are not equal
    # Load the cubes in to get the shapes
    shape_dict = {}
    for key in spw_keys_ordered:
        this_cube = read_data(data_dict[key][1])
        if this_cube is None:
            continue

        shape_dict[key] = this_cube.shape
        del this_cube

    max_shape_key = max(shape_dict, key=lambda key: shape_dict[key][2])
    max_shape = shape_dict[max_shape_key]

    if "HI" in line_names:
        idx_noise_calc = spw_keys[line_names == "HI"][0]
    else:
        idx_noise_calc = spw_keys_ordered[0]

    data_array = []
    data_info = {}
    valid_data = {}
    for kk, key in enumerate(spw_keys_ordered):

        # Load the cube in.
        this_cube = read_data(data_dict[key][1])
        if this_cube is None:
            valid_data[key] = False
            continue
        else:
            valid_data[key] = True

        try:
            this_data = this_cube.with_fill_value(0.).unitless_filled_data[:]
        except ValueError:
            valid_data[key] = False
            continue

        if key == idx_noise_calc or kk == len(spw_keys_ordered) - 1:
            noise_rms = mad_std(this_data[np.nonzero(this_data)], ignore_nan=True)
            high_val = np.nanpercentile(this_data[np.nonzero(this_data)], 99.5)

        # Also get the spectral axis. Assumes cubes are spectrally matched which is our default.
        if kk == 0:
            spectral_axis = this_cube.spectral_axis.to(u.km / u.s)

            chan_width = np.round(np.abs(np.diff(spectral_axis)[0]), 1)

        data_unit = this_cube.unit

        del this_cube

        if this_data.shape != max_shape:
            new_data = np.zeros(max_shape, dtype=this_data.dtype)

            data_slice = tuple([slice(0, shape_i) for shape_i in this_data.shape])

            new_data[data_slice] = this_data

            data_array.append(new_data.squeeze())

        else:
            data_array.append(this_data.squeeze())

        rms_approx = mad_std(sigma_clip(this_data[np.nonzero(this_data)], sigma=3.)) * data_unit
        rms_approx = np.round(rms_approx.to(u.mJy / u.beam), 2)

        data_info[key] = [rms_approx, chan_width]


    data = np.stack(data_array)

    n_panels = data.shape[0]

    # Strip units if present
    noise_rms = noise_rms.value if hasattr(noise_rms, 'unit') else noise_rms
    high_val = high_val.value if hasattr(high_val, 'unit') else high_val

    low_val = -2 * noise_rms

    # At most 2 rows, so the figure fits in the browser window. A pair of
    # panels sits side by side.
    facet_col_wrap = max(min(n_panels, 2), int(np.ceil(n_panels / 2)))

    # Each panel's 2-line annotation (SPW/line, rms, channel width) sits
    # above its image, so the row gap needs to be large enough to hold it
    # without overlapping the row above. Keep the column gap minimal since
    # there's no text between panels horizontally.
    facet_col_spacing = 0.01
    facet_row_spacing = 0.1

    fig = px.imshow(data, animation_frame=1, facet_col=0, facet_col_wrap=facet_col_wrap,
                    facet_col_spacing=facet_col_spacing, facet_row_spacing=facet_row_spacing,
                    labels=dict(animation_frame="Channel"),
                    origin='lower', color_continuous_scale='gray_r',
                    range_color=[low_val, high_val],
                    binary_string=True, binary_compression_level=5)

    # NOTE: as with the continuum figure, plotly's facet ordering with
    # facet_col_wrap doesn't match the panel order in `data`, so we need to
    # remap indices to match the annotations to the correct panel.
    ncols = facet_col_wrap
    nrows = (
        n_panels // ncols + 1
        if n_panels % ncols
        else n_panels // ncols
    )

    fig_order = np.arange(ncols * nrows)[::-1].reshape((nrows, ncols))[:, ::-1]
    oned_order = fig_order.ravel()
    oned_order = oned_order[oned_order < n_panels]

    spw_keys_ordered = [spw for spw in spw_keys_ordered if valid_data[spw]]

    # These should now be the same shape
    assert len(oned_order) == len(spw_keys_ordered)

    for index in range(n_panels):

        # Get position in data from the 1D ordering
        idx = oned_order[index]

        spw_label = spw_keys_ordered[idx]

        spw = spw_label.split("_")[0]

        line_label = data_dict[spw_label][0]

        rms_approx = data_info[spw_label][0]
        chan_width = data_info[spw_label][1]

        fig.layout.annotations[index]['text'] = f"SPW {spw} ({line_label})<br>rms={rms_approx.value:.2f} mJy/beam, Δv={chan_width.value} km/s"

    # Velocity steps
    for step in fig.layout['sliders'][0]['steps']:
        chan_num = int(step.label)

        # Update the label to include the velocity:
        step.label = f"{chan_num} ({np.round(spectral_axis[chan_num], 1)})"

    # No fixed height: it is set from the window size when written to HTML.
    # The top margin keeps the top row's annotation clear of the title.
    fig.update_layout(autosize=True,
                      title=target_name,
                      margin=dict(t=120, pad=4),
                      font=dict(family="Courier New, monospace",
                                size=15,
                                color="#7f7f7f"))

    return fig


def make_quicklook_continuum_noise_summary(all_data_dict, flux_unit=u.mJy / u.beam):
    '''
    Generate a noise summary per field per SPW to quickly identify
    outlier images.
    '''

    all_data_info = []
    all_data_info_dr = []

    for name in all_data_dict:

        data_dict = all_data_dict[name]

        # Key are in form of SPW_i, where i is the ith line in that spw.
        spw_keys = np.array(list(data_dict.keys()))

        # spw_order = np.argsort([int(key.split("_")[0]) for key in spw_keys])
        spw_order = np.argsort([key.split("_")[0] for key in spw_keys])

        spw_keys_ordered = spw_keys[spw_order]


        for key in spw_keys_ordered:

            # Load the cube in.
            this_cube = read_data(data_dict[key][1])
            if this_cube is None:
                continue

            try:
                this_data = this_cube.unitless_filled_data[:]
            except ValueError:
                continue

            freq0 = (this_cube.header['CRVAL3'] * u.Unit(this_cube.header['CUNIT3'])).to(u.GHz)
            del_freq = (this_cube.header['CDELT3'] * u.Unit(this_cube.header['CUNIT3'])).to(u.GHz)

            data_unit = this_cube.unit

            del this_cube

            # Estimate the noise. This is a ROUGH estimate only.
            rms_approx = mad_std(sigma_clip(this_data[np.isfinite(this_data)], sigma=3.)) * data_unit
            rms_approx = rms_approx.to(flux_unit).value

            peak_flux = np.nanmax(this_data) * data_unit
            peak_flux = peak_flux.to(flux_unit).value

            dr_estimate= peak_flux / rms_approx

            all_data_info.append([name, key.split("_")[0],
                                  np.round(rms_approx, 4),
                                  np.round(peak_flux, 3),
                                  np.round(dr_estimate, 1),
                                  flux_unit.to_string(),
                                  freq0.value,
                                  del_freq.value])


    df = DataFrame(all_data_info,
                   columns=['name', "spw", "rms", 'peak', 'dr',
                            "rms_unit", 'freq0', 'delta_freq'])

    df_outliers = make_outlier_field_summary(df,
                                             ntimes_rms_field_limit=8.,
                                             ntimes_rms_spw_limit=8.)

    fig = px.line(df.sort_values(by='freq0'),
                  x='freq0', y='rms', line_group='name', error_x='delta_freq',
                  color='name',
                  hover_data={'spw': True, 'freq0': ":.3f"},
                  labels={"freq0": "Freq. (GHz)",
                          "delta_freq": "Bandwidth (GHz)",
                          "spw": "SPW",
                          "rms": f"RMS ({flux_unit.to_string()})",
                          "peak": f"Peak ({flux_unit.to_string()})",
                          "dr": "DR",
                          "name": "Field"},
                  category_orders={"name": df.sort_values(by="name")['name']},
                  color_discrete_sequence=px.colors.qualitative.Safe,
                  markers=True)


    # spw_order = np.unique(df['spw']).astype("int")
    spw_order = np.unique(df['spw'])
    spw_order.sort()
    spw_order = [str(val) for val in spw_order]

    fig2 = px.line(df.sort_values(by='name'),
                  x='name', y='rms', line_group='spw', error_x='delta_freq',
                  color='spw',
                  hover_data={'spw': True, 'freq0': ":.3f"},
                  labels={"freq0": "Freq. (GHz)",
                          "delta_freq": "Bandwidth (GHz)",
                          "spw": "SPW",
                          "rms": f"RMS ({flux_unit.to_string()})",
                          "peak": f"Peak ({flux_unit.to_string()})",
                          "dr": "DR",
                          "name": "Field"},
                  category_orders={"spw": spw_order,
                                   "name": df.sort_values(by="name")['name']},
                  color_discrete_sequence=px.colors.qualitative.Safe,
                  markers=True)

    return fig, fig2, df, df_outliers


def make_quicklook_lines_noise_summary(all_data_dict, flux_unit=u.mJy / u.beam):
    '''
    Generate a noise summary per field per SPW to quickly identify
    outlier images.
    '''

    all_data_info = []

    for name in all_data_dict:

        data_dict = all_data_dict[name]

        # Key are in form of SPW_i, where i is the ith line in that spw.
        spw_keys = np.array(list(data_dict.keys()))

        # spw_order = np.argsort([int(key.split("_")[0]) for key in spw_keys])
        spw_order = np.argsort([key.split("_")[0] for key in spw_keys])

        spw_keys_ordered = spw_keys[spw_order]


        for key in spw_keys_ordered:

            line_label = data_dict[key][0]

            # Load the cube in.
            this_cube = read_data(data_dict[key][1])
            if this_cube is None:
                continue

            try:
                this_data = this_cube.unitless_filled_data[:]
            except ValueError:
                continue

            chan_width = np.round(np.abs(np.diff(this_cube.spectral_axis)[0]), 1)

            data_unit = this_cube.unit

            del this_cube

            # Estimate the noise. This is a ROUGH estimate only.
            rms_approx = mad_std(sigma_clip(this_data[np.isfinite(this_data)], sigma=3.)) * data_unit
            rms_approx = rms_approx.to(flux_unit).value

            peak_flux = np.nanmax(this_data) * data_unit
            peak_flux = peak_flux.to(flux_unit).value

            dr_estimate= peak_flux / rms_approx

            all_data_info.append([name, key.split("_")[0],
                                  np.round(rms_approx, 4),
                                  np.round(peak_flux, 3),
                                  np.round(dr_estimate, 1),
                                  flux_unit.to_string(),
                                  chan_width.to(u.km / u.s).value,
                                  line_label])

    df = DataFrame(all_data_info,
                   columns=['name', "spw",
                            "rms", 'peak', 'dr',
                            "rms_unit",
                            'chan_width', 'line_name'])

    # Try to identify clear outliers
    df_outliers = make_outlier_field_summary(df,
                                             ntimes_rms_field_limit=2.,
                                             ntimes_rms_spw_limit=2.5)

    fig = px.line(df.sort_values(by='line_name'),
                  x='line_name', y='rms', line_group='name',
                  color='name',
                  hover_data={'spw': True, 'chan_width': ":.2f"},
                  labels={"spw": "SPW",
                          "rms": f"RMS ({flux_unit.to_string()})",
                          "peak": f"Peak ({flux_unit.to_string()})",
                          "dr": "DR",
                          "name": "Field",
                          "chan_width": "Channel (km/s)",
                          "line_name": "Spectral Line"},
                  category_orders={"name": df.sort_values(by="name")['name']},
                  color_discrete_sequence=px.colors.qualitative.Safe,
                  markers=True)

    fig2 = px.line(df.sort_values(by='name'),
                  x='name', y='rms', line_group='line_name',
                  color='line_name',
                  hover_data={'line_name': True, 'chan_width': ":.2f"},
                  labels={"spw": "SPW",
                          "rms": f"RMS ({flux_unit.to_string()})",
                          "peak": f"Peak ({flux_unit.to_string()})",
                          "dr": "DR",
                          "name": "Field",
                          "chan_width": "Channel (km/s)",
                          "line_name": "Spectral Line"},
                  category_orders={"line_name": df.sort_values(by="line_name")['line_name'],
                                   "name": df.sort_values(by="name")['name']},
                  color_discrete_sequence=px.colors.qualitative.Safe,
                  markers=True)

    return fig, fig2, df, df_outliers


def make_outlier_field_summary(df,
                               ntimes_rms_field_limit=2.,
                               ntimes_rms_spw_limit=2.5):
    '''
    Identify fields with outliers in noise to identify
    fields to take a closer look at.


    '''
    import pandas as pd

    df_outliers = DataFrame()

    for this_field in df['name'].unique():

        df_this_field = df[df['name'] == this_field]

        these_rms = df_this_field['rms'][df_this_field['rms'] != 0]

        # x higher than lowest noise
        ntimes_rms = these_rms / these_rms.min()

        is_outlier = ntimes_rms >= ntimes_rms_field_limit

        is_outlier_index = is_outlier[is_outlier].index

        # No outliers
        if is_outlier_index.size == 0:
            continue

        df_outliers = pd.concat([df_outliers, df.iloc[is_outlier_index]])

    # Append outliers across SPW

    for this_spw in df['spw'].unique():

        df_this_spw = df[df['spw'] == this_spw]

        these_rms = df_this_spw['rms'][df_this_spw['rms']!=0]

        ntimes_rms = these_rms / these_rms.median()

        is_outlier = ntimes_rms >= ntimes_rms_spw_limit
        is_outlier_index = is_outlier[is_outlier].index

        # No outliers
        if is_outlier_index.size == 0:
            continue

        df_outliers = pd.concat([df_outliers, df.iloc[is_outlier_index]])

    if df_outliers.empty:
        return df_outliers
    else:
        return df_outliers.drop_duplicates().sort_values('name')
